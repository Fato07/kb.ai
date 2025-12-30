"""File system monitoring module for KB Intelligence.

This module provides functionality to track file changes during debugging sessions.
"""

import asyncio
import json
import fnmatch
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Optional, Any, Set, TYPE_CHECKING
from collections import defaultdict, deque
import uuid
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler, FileModifiedEvent

if TYPE_CHECKING:
    from storage.sqlite_manager import DatabaseManager

from core.event_types import EventType, capture_event


class FileSystemMonitor:
    """Monitors file system changes during debugging sessions."""
    
    def __init__(self, watch_paths: List[Path] = None, db_manager: 'DatabaseManager' = None):
        """Initialize file system monitor.
        
        Args:
            watch_paths: Paths to monitor for changes
            db_manager: DatabaseManager for SQLite storage
        """
        self.watch_paths = watch_paths or [Path.cwd()]
        self.db_manager = db_manager
        
        # Ignore patterns
        self.ignore_patterns = [
            '**/node_modules/**',
            '**/.git/**',
            '**/__pycache__/**',
            '*.pyc',
            '**/.pytest_cache/**',
            '**/venv/**',
            '**/env/**',
            '*.log',
            '*.tmp',
            '*.swp',
            '*.swo',
            '.DS_Store',
            '**/.venv/**',
            '**/build/**',
            '**/dist/**',
            '*.egg-info/**',
            '**/.tox/**',
            '**/.coverage',
            '**/.mypy_cache/**',
            '**/.ruff_cache/**',
            '**/captured_*.json'  # Ignore our own capture files
        ]
        
        # Session management
        self.active_sessions: Dict[str, Dict[str, Any]] = {}
        self.session_timelines: Dict[str, deque] = defaultdict(lambda: deque(maxlen=100))
        
        # File system observer
        self.observer = Observer()
        self.event_handler = KBFileEventHandler(self)
        self._monitoring = False
        
        # Session data stored in memory
        self.captured_sessions = []
    
    def start_session(self, error_info: Dict[str, Any]) -> str:
        """Start a new debugging session when error detected.
        
        Args:
            error_info: Information about the detected error
            
        Returns:
            Session ID for tracking
        """
        session_id = str(uuid.uuid4())[:8]
        self.active_sessions[session_id] = {
            'id': session_id,
            'start_time': datetime.now().isoformat(),
            'error_info': error_info,
            'status': 'active',
            'files_changed': set()  # Track unique files changed
        }
        print(f"📁 Started file monitoring session: {session_id}")
        return session_id
    
    def end_session(self, session_id: str, resolution_info: Dict[str, Any] = None) -> Optional[Dict[str, Any]]:
        """End a debugging session when resolved.
        
        Args:
            session_id: Session to end
            resolution_info: Information about how the error was resolved
            
        Returns:
            The completed session data
        """
        if session_id not in self.active_sessions:
            return None
        
        session = self.active_sessions[session_id]
        session['end_time'] = datetime.now().isoformat()
        session['status'] = 'resolved' if resolution_info else 'abandoned'
        session['resolution_info'] = resolution_info
        session['timeline'] = list(self.session_timelines[session_id])
        session['files_changed'] = list(session['files_changed'])  # Convert set to list for JSON
        
        # Calculate session duration
        start_time = datetime.fromisoformat(session['start_time'])
        end_time = datetime.fromisoformat(session['end_time'])
        session['duration_seconds'] = (end_time - start_time).total_seconds()
        
        # Store session summary in database
        if self.db_manager:
            try:
                content = f"File monitoring session ended: {session_id}\n"
                content += f"Files changed: {len(session['files_changed'])}\n"
                content += f"Duration: {session['duration_seconds']:.1f} seconds"
                
                event_data = {
                    'content': content,
                    'metadata': {
                        'session_id': session_id,
                        'status': session['status'],
                        'files_changed': session['files_changed'],
                        'duration_seconds': session['duration_seconds'],
                        'error_info': session.get('error_info', {}),
                        'resolution_info': session.get('resolution_info', {})
                    }
                }
                
                capture_event(
                    self.db_manager,
                    EventType.FILE_MODIFIED,
                    event_data
                )
            except Exception as e:
                print(f"Failed to store session summary in database: {e}")
        
        # Keep in memory for current session
        self.captured_sessions.append(session)
        
        print(f"📁 Ended session {session_id}: {len(session['files_changed'])} files changed")
        
        # Clean up
        del self.active_sessions[session_id]
        del self.session_timelines[session_id]
        
        return session
    
    def should_ignore(self, path: str) -> bool:
        """Check if path should be ignored based on patterns.
        
        Args:
            path: File path to check
            
        Returns:
            True if path should be ignored
        """
        path_str = str(path)
        path_parts = path_str.split('/')
        
        # Check if any part of the path matches ignore patterns
        for pattern in self.ignore_patterns:
            # Direct file pattern match
            if fnmatch.fnmatch(Path(path_str).name, pattern):
                return True
            
            # Check if any directory in path should be ignored
            for part in path_parts:
                if part and fnmatch.fnmatch(part, pattern.strip('*/')):
                    return True
            
            # Full path pattern match
            if '**' in pattern:
                if fnmatch.fnmatch(path_str, pattern):
                    return True
            else:
                # Simple pattern match
                if pattern in path_str:
                    return True
        
        return False
    
    def record_file_change(self, file_path: str, change_type: str) -> None:
        """Record a file change event.
        
        Args:
            file_path: Path to the changed file
            change_type: Type of change (modified, created, deleted, moved)
        """
        if self.should_ignore(file_path):
            return
        
        try:
            # Create relative path for better readability
            relative_path = str(Path(file_path).relative_to(Path.cwd()))
        except ValueError:
            # If file is outside cwd, use absolute path
            relative_path = file_path
        
        event = {
            'timestamp': datetime.now().isoformat(),
            'file': file_path,
            'type': change_type,
            'relative_path': relative_path
        }
        
        # Store in database if available
        if self.db_manager and self.active_sessions:
            try:
                # Map change types to event types
                event_type_map = {
                    'modified': EventType.FILE_MODIFIED,
                    'created': EventType.FILE_CREATED,
                    'deleted': EventType.FILE_DELETED,
                    'moved': EventType.FILE_RENAMED
                }
                
                content = f"File {change_type}: {relative_path}"
                
                event_data = {
                    'content': content,
                    'metadata': {
                        'file_path': file_path,
                        'relative_path': relative_path,
                        'change_type': change_type,
                        'session_ids': list(self.active_sessions.keys())
                    }
                }
                
                capture_event(
                    self.db_manager,
                    event_type_map.get(change_type.split()[0], EventType.FILE_MODIFIED),
                    event_data
                )
            except Exception as e:
                print(f"Failed to store file change in database: {e}")
        
        # Add to all active sessions
        for session_id, session in self.active_sessions.items():
            self.session_timelines[session_id].append(event)
            session['files_changed'].add(relative_path)
    
    async def start_monitoring(self) -> None:
        """Start file system monitoring."""
        if self._monitoring:
            return
        
        for watch_path in self.watch_paths:
            if watch_path.exists():
                self.observer.schedule(
                    self.event_handler,
                    str(watch_path),
                    recursive=True
                )
                print(f"📁 Monitoring files in: {watch_path}")
        
        self.observer.start()
        self._monitoring = True
    
    def stop_monitoring(self) -> None:
        """Stop file system monitoring."""
        if not self._monitoring:
            return
            
        self.observer.stop()
        self.observer.join()
        self._monitoring = False
        print("📁 File monitoring stopped")
    
    def get_session_timeline(self, session_id: str) -> List[Dict[str, Any]]:
        """Get timeline for a specific session.
        
        Args:
            session_id: Session ID to get timeline for
            
        Returns:
            List of file change events
        """
        # Check active sessions first
        if session_id in self.session_timelines:
            return list(self.session_timelines[session_id])
        
        # Check completed sessions
        for session in self.captured_sessions:
            if session['id'] == session_id:
                return session.get('timeline', [])
        
        return []
    
    def get_active_sessions(self) -> List[Dict[str, Any]]:
        """Get all active debugging sessions.
        
        Returns:
            List of active session data
        """
        # Convert sets to lists for JSON serialization
        sessions = []
        for session in self.active_sessions.values():
            session_copy = session.copy()
            session_copy['files_changed'] = list(session['files_changed'])
            sessions.append(session_copy)
        return sessions
    
    def get_recent_sessions(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Get most recent completed sessions.
        
        Args:
            limit: Maximum number of sessions to return
            
        Returns:
            List of recent session data
        """
        return self.captured_sessions[-limit:]
    
    def clear_sessions(self) -> None:
        """Clear all captured sessions."""
        self.captured_sessions.clear()
        
        # Also clear file change events from database
        if self.db_manager:
            count = 0
            for event_type in [EventType.FILE_MODIFIED, EventType.FILE_CREATED, 
                              EventType.FILE_DELETED, EventType.FILE_RENAMED]:
                count += self.db_manager.clear_events_by_type(event_type)
            print(f"📁 Cleared {count} file change events from database")
        else:
            print("📁 All file monitoring sessions cleared (memory only)")
    
    def get_statistics(self) -> Dict[str, Any]:
        """Get statistics about file monitoring sessions.
        
        Returns:
            Dictionary with session statistics
        """
        if not self.captured_sessions:
            return {
                'total_sessions': 0,
                'active_sessions': len(self.active_sessions),
                'resolved_sessions': 0,
                'abandoned_sessions': 0,
                'average_files_changed': 0,
                'average_duration_seconds': 0
            }
        
        resolved = sum(1 for s in self.captured_sessions if s.get('status') == 'resolved')
        abandoned = sum(1 for s in self.captured_sessions if s.get('status') == 'abandoned')
        
        files_changed_counts = [len(s.get('files_changed', [])) for s in self.captured_sessions]
        avg_files = sum(files_changed_counts) / len(files_changed_counts) if files_changed_counts else 0
        
        durations = [s.get('duration_seconds', 0) for s in self.captured_sessions if 'duration_seconds' in s]
        avg_duration = sum(durations) / len(durations) if durations else 0
        
        return {
            'total_sessions': len(self.captured_sessions),
            'active_sessions': len(self.active_sessions),
            'resolved_sessions': resolved,
            'abandoned_sessions': abandoned,
            'average_files_changed': round(avg_files, 2),
            'average_duration_seconds': round(avg_duration, 2)
        }


class KBFileEventHandler(FileSystemEventHandler):
    """Handles file system events for KB Intelligence."""
    
    def __init__(self, monitor: FileSystemMonitor):
        """Initialize the event handler.
        
        Args:
            monitor: The FileSystemMonitor instance
        """
        self.monitor = monitor
        super().__init__()
    
    def on_modified(self, event):
        """Handle file modification events."""
        if not event.is_directory:
            self.monitor.record_file_change(event.src_path, 'modified')
    
    def on_created(self, event):
        """Handle file creation events."""
        if not event.is_directory:
            self.monitor.record_file_change(event.src_path, 'created')
    
    def on_deleted(self, event):
        """Handle file deletion events."""
        if not event.is_directory:
            self.monitor.record_file_change(event.src_path, 'deleted')
    
    def on_moved(self, event):
        """Handle file move/rename events."""
        if not event.is_directory:
            self.monitor.record_file_change(
                event.dest_path, 
                f'moved from {event.src_path}'
            )