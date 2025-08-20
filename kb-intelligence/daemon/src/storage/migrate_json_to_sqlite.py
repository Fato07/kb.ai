#!/usr/bin/env python3
"""Migration script to convert JSON storage to SQLite database.

This script migrates existing captured events from JSON files to the new SQLite database.
"""

import json
import sys
from pathlib import Path
from datetime import datetime
import argparse

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from storage.sqlite_manager import DatabaseManager
from core.event_types import EventType, determine_severity


def parse_timestamp(timestamp_str):
    """Parse various timestamp formats to unix timestamp."""
    try:
        # Try ISO format first
        dt = datetime.fromisoformat(timestamp_str.replace('Z', '+00:00'))
        return dt.timestamp()
    except:
        try:
            # Try other common formats
            dt = datetime.strptime(timestamp_str, '%Y-%m-%d %H:%M:%S')
            return dt.timestamp()
        except:
            # Default to current time if parsing fails
            return datetime.now().timestamp()


def migrate_terminal_captures(json_path: Path, db: DatabaseManager):
    """Migrate terminal error captures from JSON to SQLite.
    
    Args:
        json_path: Path to captured_errors.json
        db: DatabaseManager instance
    """
    if not json_path.exists():
        print(f"No terminal captures found at {json_path}")
        return 0
    
    with open(json_path, 'r') as f:
        captures = json.load(f)
    
    migrated = 0
    for capture in captures:
        try:
            # Prepare event data
            content = f"Command: {capture.get('command', 'Unknown')}\n"
            content += f"Output: {capture.get('output', '')}\n"
            content += f"Error: {capture.get('error_output', '')}"
            
            metadata = {
                'command': capture.get('command', ''),
                'stdout': capture.get('output', ''),
                'stderr': capture.get('error_output', ''),
                'command_history': capture.get('command_history', []),
                'detected_patterns': capture.get('detected_patterns', []),
                'severity': determine_severity(content)
            }
            
            # Store event
            event_id = db.store_event(
                event_type=EventType.ERROR_DETECTED,
                content=content,
                metadata=metadata
            )
            
            # Create problem correlation
            db.find_or_create_problem(event_id, content)
            
            migrated += 1
            
        except Exception as e:
            print(f"Failed to migrate capture: {e}")
    
    return migrated


def migrate_git_captures(json_path: Path, db: DatabaseManager):
    """Migrate git fix captures from JSON to SQLite.
    
    Args:
        json_path: Path to captured_git_events.json
        db: DatabaseManager instance
    """
    if not json_path.exists():
        print(f"No git captures found at {json_path}")
        return 0
    
    with open(json_path, 'r') as f:
        captures = json.load(f)
    
    migrated = 0
    for capture in captures:
        try:
            # Prepare event data
            commit = capture.get('commit', {})
            content = f"Git fix commit: {commit.get('hash', 'Unknown')}\n"
            content += f"Message: {commit.get('message', '')}\n"
            content += f"Author: {commit.get('author', '')}"
            
            metadata = {
                'repository': capture.get('repository', ''),
                'commit': commit,
                'correlated_errors': capture.get('correlated_errors', []),
                'timestamp': parse_timestamp(capture.get('timestamp', ''))
            }
            
            # Store event
            db.store_event(
                event_type=EventType.GIT_FIX_DETECTED,
                content=content,
                metadata=metadata
            )
            
            migrated += 1
            
        except Exception as e:
            print(f"Failed to migrate git capture: {e}")
    
    return migrated


def migrate_file_changes(json_path: Path, db: DatabaseManager):
    """Migrate file system monitoring sessions from JSON to SQLite.
    
    Args:
        json_path: Path to captured_file_changes.json
        db: DatabaseManager instance
    """
    if not json_path.exists():
        print(f"No file changes found at {json_path}")
        return 0
    
    with open(json_path, 'r') as f:
        data = json.load(f)
    
    sessions = data.get('sessions', {})
    migrated = 0
    
    for session_id, session in sessions.items():
        try:
            # Store session start event
            content = f"File monitoring session started\n"
            content += f"Trigger: {session.get('trigger', {}).get('command', 'Unknown')}"
            
            metadata = {
                'session_id': session_id,
                'trigger': session.get('trigger', {}),
                'start_time': parse_timestamp(session.get('start_time', '')),
                'status': session.get('status', 'unknown')
            }
            
            db.store_event(
                event_type=EventType.FILE_MODIFIED,
                content=content,
                metadata=metadata
            )
            
            # Store file change events
            for file_change in session.get('files_changed', []):
                change_content = f"File changed: {file_change['path']}\n"
                change_content += f"Type: {file_change['change_type']}"
                
                db.store_event(
                    event_type=EventType.FILE_MODIFIED,
                    content=change_content,
                    metadata={
                        'session_id': session_id,
                        'file_path': file_change['path'],
                        'change_type': file_change['change_type'],
                        'timestamp': parse_timestamp(file_change['timestamp'])
                    }
                )
            
            migrated += 1
            
        except Exception as e:
            print(f"Failed to migrate session {session_id}: {e}")
    
    return migrated


def main():
    """Main migration entry point."""
    parser = argparse.ArgumentParser(description='Migrate KB Intelligence JSON data to SQLite')
    parser.add_argument(
        '--data-dir',
        type=Path,
        default=Path.cwd(),
        help='Directory containing JSON data files (default: current directory)'
    )
    parser.add_argument(
        '--db-path',
        type=Path,
        default=Path.cwd() / 'kb_intelligence.db',
        help='Path for SQLite database (default: ./kb_intelligence.db)'
    )
    parser.add_argument(
        '--batch-size',
        type=int,
        default=1000,
        help='Batch size for database operations (default: 1000)'
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Preview migration without making changes'
    )
    
    args = parser.parse_args()
    
    # Check for JSON files
    terminal_json = args.data_dir / 'captured_errors.json'
    git_json = args.data_dir / 'captured_git_events.json'
    file_json = args.data_dir / 'captured_file_changes.json'
    
    if not any([terminal_json.exists(), git_json.exists(), file_json.exists()]):
        print(f"No JSON data files found in {args.data_dir}")
        return
    
    if args.dry_run:
        print("DRY RUN - No changes will be made")
        print(f"\nFiles found:")
        if terminal_json.exists():
            print(f"  - {terminal_json}")
        if git_json.exists():
            print(f"  - {git_json}")
        if file_json.exists():
            print(f"  - {file_json}")
        print(f"\nDatabase will be created at: {args.db_path}")
        return
    
    # Initialize database
    print(f"Initializing database at {args.db_path}")
    db = DatabaseManager(str(args.db_path))
    
    # Migrate each data type
    total_migrated = 0
    
    print("\nMigrating terminal captures...")
    terminal_migrated = migrate_terminal_captures(terminal_json, db)
    print(f"  Migrated {terminal_migrated} terminal captures")
    total_migrated += terminal_migrated
    
    print("\nMigrating git captures...")
    git_migrated = migrate_git_captures(git_json, db)
    print(f"  Migrated {git_migrated} git captures")
    total_migrated += git_migrated
    
    print("\nMigrating file monitoring sessions...")
    file_migrated = migrate_file_changes(file_json, db)
    print(f"  Migrated {file_migrated} file monitoring sessions")
    total_migrated += file_migrated
    
    # Show final statistics
    print(f"\nMigration complete! Total events migrated: {total_migrated}")
    
    stats = db.get_statistics()
    print("\nDatabase statistics:")
    print(f"  Total events: {stats['total_events']}")
    print(f"  Total problems: {stats['total_problems']}")
    print(f"  Events by type:")
    for event_type, count in stats['events_by_type'].items():
        print(f"    {event_type}: {count}")


if __name__ == '__main__':
    main()