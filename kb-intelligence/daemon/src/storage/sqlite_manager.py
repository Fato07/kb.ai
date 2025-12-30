"""SQLite database manager for KB Intelligence.

This module provides the DatabaseManager class for persistent storage of events,
problems, solutions, and their correlations using SQLite.
"""

import sqlite3
import json
import hashlib
import time
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Optional, Dict, List, Any


class DatabaseManager:
    """Manages SQLite database operations for KB Intelligence."""
    
    def __init__(self, db_path: str):
        """Initialize the database manager.
        
        Args:
            db_path: Path to the SQLite database file
        """
        self.db_path = db_path
        self._init_database()
        self._run_migrations()
        self._configure_pragmas()
    
    def _init_database(self):
        """Initialize database and ensure directory exists."""
        db_file = Path(self.db_path)
        db_file.parent.mkdir(parents=True, exist_ok=True)
    
    def _configure_pragmas(self):
        """Configure SQLite for optimal performance."""
        with self._get_connection() as conn:
            # Enable WAL mode for better concurrency
            conn.execute("PRAGMA journal_mode=WAL")
            # Balance between safety and speed
            conn.execute("PRAGMA synchronous=NORMAL")
            # Increase cache size (10MB)
            conn.execute("PRAGMA cache_size=10000")
            # Use memory for temp storage
            conn.execute("PRAGMA temp_store=MEMORY")
            # Enable memory-mapped I/O (256MB)
            conn.execute("PRAGMA mmap_size=268435456")
    
    @contextmanager
    def _get_connection(self):
        """Get a database connection with proper cleanup.
        
        Yields:
            sqlite3.Connection: Database connection
        """
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()
    
    @contextmanager
    def _transaction(self):
        """Execute operations within a transaction.
        
        Yields:
            sqlite3.Connection: Database connection with transaction
        """
        with self._get_connection() as conn:
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
    
    def _run_migrations(self):
        """Execute pending database migrations."""
        migrations_dir = Path(__file__).parent / 'migrations'
        
        with self._transaction() as conn:
            # Create migrations table if it doesn't exist
            conn.execute("""
                CREATE TABLE IF NOT EXISTS migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at REAL NOT NULL,
                    description TEXT
                )
            """)
            
            # Get current version
            cursor = conn.execute("SELECT MAX(version) FROM migrations")
            current_version = cursor.fetchone()[0] or 0
            
            # Apply pending migrations
            if migrations_dir.exists():
                for migration_file in sorted(migrations_dir.glob('*.sql')):
                    # Extract version from filename (e.g., 001_initial_schema.sql)
                    version = int(migration_file.stem.split('_')[0])
                    
                    if version > current_version:
                        self._apply_migration(conn, migration_file, version)
    
    def _apply_migration(self, conn: sqlite3.Connection, migration_file: Path, version: int):
        """Apply a single migration file.
        
        Args:
            conn: Database connection
            migration_file: Path to migration SQL file
            version: Migration version number
        """
        with open(migration_file, 'r') as f:
            sql = f.read()
        
        # Execute migration
        conn.executescript(sql)
        
        # Record migration
        conn.execute(
            "INSERT INTO migrations (version, applied_at, description) VALUES (?, ?, ?)",
            (version, time.time(), migration_file.stem)
        )
        
        print(f"Applied migration: {migration_file.name}")
    
    def store_event(self, event_type: str, content: str, metadata: Optional[Dict] = None) -> int:
        """Store an event with deduplication logic.
        
        Args:
            event_type: Type of event (e.g., 'error', 'command', 'file_change')
            content: Event content
            metadata: Additional metadata as dictionary
            
        Returns:
            Event ID (may be existing if deduplicated)
        """
        # Generate signature for deduplication (5-minute windows)
        time_window = int(time.time() / 300) * 300
        signature = self._generate_signature(event_type, content, time_window)
        
        with self._transaction() as conn:
            # Check for duplicate within time window
            cursor = conn.execute(
                """SELECT id FROM events 
                   WHERE type = ? AND timestamp > ? 
                   AND json_extract(metadata, '$.signature') = ?""",
                (event_type, time.time() - 300, signature)
            )
            existing = cursor.fetchone()
            
            if existing:
                return existing[0]
            
            # Insert new event
            cursor = conn.execute(
                """INSERT INTO events (type, timestamp, content, metadata) 
                   VALUES (?, ?, ?, ?)""",
                (event_type, time.time(), content, json.dumps({
                    **(metadata or {}),
                    'signature': signature
                }))
            )
            
            return cursor.lastrowid
    
    def _generate_signature(self, event_type: str, content: str, time_window: int) -> str:
        """Generate hash-based signature for deduplication.
        
        Args:
            event_type: Type of event
            content: Event content
            time_window: Time window for grouping
            
        Returns:
            Hexadecimal signature string
        """
        normalized = self._normalize_content(content)
        data = f"{event_type}:{normalized}:{time_window}"
        return hashlib.sha256(data.encode()).hexdigest()[:16]
    
    def _normalize_content(self, content: str) -> str:
        """Normalize content for consistent hashing.
        
        Args:
            content: Raw content
            
        Returns:
            Normalized content
        """
        # Remove timestamps
        normalized = re.sub(r'\b\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}\b', '', content)
        # Remove process IDs
        normalized = re.sub(r'\bpid[:\s]\d+\b', '', normalized, flags=re.I)
        # Normalize whitespace
        normalized = ' '.join(normalized.split())
        
        return normalized.lower()
    
    def find_or_create_problem(self, event_id: int, content: str) -> int:
        """Identify or create a problem from an event.
        
        Args:
            event_id: ID of the triggering event
            content: Event content for problem extraction
            
        Returns:
            Problem ID
        """
        problem_signature = self._extract_problem_signature(content)
        
        with self._transaction() as conn:
            # Check for existing problem
            cursor = conn.execute(
                "SELECT id, occurrences FROM problems WHERE signature = ?",
                (problem_signature,)
            )
            problem = cursor.fetchone()
            
            if problem:
                # Update existing problem
                conn.execute(
                    """UPDATE problems 
                       SET occurrences = occurrences + 1, last_seen = ? 
                       WHERE id = ?""",
                    (time.time(), problem['id'])
                )
                problem_id = problem['id']
            else:
                # Create new problem
                cursor = conn.execute(
                    "INSERT INTO problems (signature, first_seen) VALUES (?, ?)",
                    (problem_signature, time.time())
                )
                problem_id = cursor.lastrowid
            
            # Create correlation
            conn.execute(
                """INSERT OR IGNORE INTO correlations (event_id, problem_id) 
                   VALUES (?, ?)""",
                (event_id, problem_id)
            )
            
            return problem_id
    
    def _extract_problem_signature(self, content: str) -> str:
        """Extract normalized problem signature from content.
        
        Args:
            content: Raw error content
            
        Returns:
            Problem signature hash
        """
        # Remove timestamps
        normalized = re.sub(r'\b\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}\b', '', content)
        # Remove PIDs
        normalized = re.sub(r'\bpid[:\s]\d+\b', '', normalized, flags=re.I)
        # Remove memory addresses
        normalized = re.sub(r'0x[0-9a-fA-F]+', '0xADDR', normalized)
        # Normalize line numbers
        normalized = re.sub(r'line \d+', 'line N', normalized)
        
        # Extract key error pattern
        if 'error' in normalized.lower():
            match = re.search(r'error[:\s]*(.*?)(?:\n|$)', normalized, re.I)
            if match:
                normalized = match.group(1).strip()
        
        return hashlib.sha256(normalized.encode()).hexdigest()[:32]
    
    def get_recent_events(self, limit: int = 10, event_type: Optional[str] = None) -> List[Dict]:
        """Get recent events with optional filtering.
        
        Args:
            limit: Maximum number of events to return
            event_type: Optional filter by event type
            
        Returns:
            List of event dictionaries
        """
        with self._get_connection() as conn:
            if event_type:
                cursor = conn.execute(
                    """SELECT * FROM events 
                       WHERE type = ? 
                       ORDER BY timestamp DESC 
                       LIMIT ?""",
                    (event_type, limit)
                )
            else:
                cursor = conn.execute(
                    "SELECT * FROM events ORDER BY timestamp DESC LIMIT ?",
                    (limit,)
                )
            
            events = []
            for row in cursor:
                event = dict(row)
                # Parse JSON metadata
                if event['metadata']:
                    event['metadata'] = json.loads(event['metadata'])
                events.append(event)
            
            return events
    
    def get_problem_history(self, problem_id: int) -> Dict:
        """Get problem details with related events.
        
        Args:
            problem_id: Problem ID
            
        Returns:
            Problem details with correlated events
        """
        with self._get_connection() as conn:
            # Get problem details
            cursor = conn.execute(
                "SELECT * FROM problems WHERE id = ?",
                (problem_id,)
            )
            problem = cursor.fetchone()
            
            if not problem:
                return {}
            
            problem_dict = dict(problem)
            
            # Get correlated events
            cursor = conn.execute(
                """SELECT e.* FROM events e
                   JOIN correlations c ON e.id = c.event_id
                   WHERE c.problem_id = ?
                   ORDER BY e.timestamp DESC""",
                (problem_id,)
            )
            
            events = []
            for row in cursor:
                event = dict(row)
                if event['metadata']:
                    event['metadata'] = json.loads(event['metadata'])
                events.append(event)
            
            problem_dict['correlated_events'] = events
            return problem_dict
    
    def store_events_batch(self, events: List[Dict]) -> List[int]:
        """Store multiple events efficiently.
        
        Args:
            events: List of event dictionaries with keys: type, content, metadata
            
        Returns:
            List of event IDs
        """
        event_ids = []
        
        with self._transaction() as conn:
            for event in events:
                cursor = conn.execute(
                    """INSERT INTO events (type, timestamp, content, metadata) 
                       VALUES (?, ?, ?, ?)""",
                    (
                        event['type'],
                        event.get('timestamp', time.time()),
                        event['content'],
                        json.dumps(event.get('metadata', {}))
                    )
                )
                event_ids.append(cursor.lastrowid)
        
        return event_ids
    
    def update_solution_effectiveness(self, solution_id: int, success: bool):
        """Update solution effectiveness metrics.
        
        Args:
            solution_id: Solution ID
            success: Whether the solution was successful
        """
        with self._transaction() as conn:
            if success:
                conn.execute(
                    "UPDATE solutions SET success_count = success_count + 1 WHERE id = ?",
                    (solution_id,)
                )
            else:
                conn.execute(
                    "UPDATE solutions SET failure_count = failure_count + 1 WHERE id = ?",
                    (solution_id,)
                )
    
    def get_statistics(self) -> Dict[str, Any]:
        """Get database statistics.
        
        Returns:
            Dictionary with various statistics
        """
        with self._get_connection() as conn:
            stats = {}
            
            # Total events
            cursor = conn.execute("SELECT COUNT(*) FROM events")
            stats['total_events'] = cursor.fetchone()[0]
            
            # Events by type
            cursor = conn.execute(
                "SELECT type, COUNT(*) as count FROM events GROUP BY type"
            )
            stats['events_by_type'] = {row['type']: row['count'] for row in cursor}
            
            # Total problems
            cursor = conn.execute("SELECT COUNT(*) FROM problems")
            stats['total_problems'] = cursor.fetchone()[0]
            
            # Active problems (last 24 hours)
            cursor = conn.execute(
                "SELECT COUNT(*) FROM problems WHERE last_seen > ?",
                (time.time() - 86400,)
            )
            stats['active_problems'] = cursor.fetchone()[0]
            
            return stats
    
    def clear_events_by_type(self, event_type: str) -> int:
        """Clear all events of a specific type.
        
        Args:
            event_type: Type of events to clear
            
        Returns:
            Number of events deleted
        """
        with self._transaction() as conn:
            # First get count for return value
            cursor = conn.execute(
                "SELECT COUNT(*) FROM events WHERE type = ?",
                (event_type,)
            )
            count = cursor.fetchone()[0]
            
            # Delete the events
            conn.execute(
                "DELETE FROM events WHERE type = ?",
                (event_type,)
            )
            
            return count