#!/usr/bin/env python3
"""KB Intelligence Daemon - Terminal capture and error detection service."""

import asyncio
import signal
import sys
from pathlib import Path
from typing import Optional, List
import argparse
import json

from capture import TerminalCapture, GitCapture, FileSystemMonitor
from storage.sqlite_manager import DatabaseManager


class KBDaemon:
    """Main daemon for KB Intelligence terminal monitoring."""
    
    def __init__(self, capture_path: Optional[Path] = None, watch_paths: Optional[List[Path]] = None, 
                 disable_fs_monitor: bool = False):
        """Initialize the KB daemon.
        
        Args:
            capture_path: Path to store captured errors
            watch_paths: Paths to watch for git repositories
            disable_fs_monitor: Disable file system monitoring
        """
        # Initialize database manager
        db_path = capture_path.parent / "kb_intelligence.db" if capture_path else Path.cwd() / "kb_intelligence.db"
        self.db_manager = DatabaseManager(str(db_path))
        print(f"Using SQLite database: {db_path}")
        
        self.capture = TerminalCapture(storage_path=capture_path, db_manager=self.db_manager)
        self.git_capture = GitCapture(
            watch_paths=watch_paths,
            storage_path=capture_path.parent / "captured_git_events.json" if capture_path else None
        )
        self.fs_monitor = FileSystemMonitor(
            watch_paths=watch_paths,
            storage_path=capture_path.parent / "captured_file_changes.json" if capture_path else None
        )
        self.running = False
        self.monitor_task: Optional[asyncio.Task] = None
        self.git_monitor_task: Optional[asyncio.Task] = None
        self.fs_monitor_task: Optional[asyncio.Task] = None
        self.watch_paths = watch_paths
        self.active_session_id: Optional[str] = None
        self.disable_fs_monitor = disable_fs_monitor
    
    async def start(self):
        """Start the daemon."""
        self.running = True
        print("KB Intelligence Daemon started")
        print(f"Storing captures at: {self.capture.storage_path}")
        print("Press Ctrl+C to stop")
        
        # Set up signal handlers
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, self._signal_handler)
        
        # Start monitoring
        self.monitor_task = asyncio.create_task(self._monitor_loop())
        
        # Start git monitoring if watch paths provided
        if self.watch_paths:
            self.git_monitor_task = asyncio.create_task(self.monitor_git())
            print(f"Monitoring git repositories in: {', '.join(str(p) for p in self.watch_paths)}")
        
        # Start file system monitoring
        if not self.disable_fs_monitor:
            await self.fs_monitor.start_monitoring()
        
        try:
            await asyncio.gather(
                self.monitor_task,
                self.git_monitor_task if self.git_monitor_task else asyncio.sleep(0)
            )
        except asyncio.CancelledError:
            pass
    
    def _signal_handler(self, _signum, _frame):
        """Handle shutdown signals."""
        print("\nShutting down KB Intelligence Daemon...")
        self.running = False
        if self.monitor_task:
            self.monitor_task.cancel()
        if self.git_monitor_task:
            self.git_monitor_task.cancel()
        if not self.disable_fs_monitor:
            self.fs_monitor.stop_monitoring()
    
    async def _monitor_loop(self):
        """Main monitoring loop."""
        while self.running:
            # In a real implementation, this would monitor actual terminal activity
            # For now, we'll provide a simple interface for testing
            await asyncio.sleep(1)
    
    async def monitor_git(self):
        """Monitor git repositories for fix commits."""
        print("Git monitoring started")
        
        while self.running:
            try:
                results = await self.git_capture.monitor_all_repositories()
                
                for repo, captures in results.items():
                    for capture in captures:
                        print(f"\n🔧 GIT FIX DETECTED in {repo}!")
                        print(f"   Commit: {capture['commit']['message']}")
                        print(f"   Author: {capture['commit']['author']}")
                        print(f"   Correlated errors: {len(capture['correlated_errors'])}")
                        
                        if capture['correlated_errors']:
                            print("   Related errors:")
                            for err in capture['correlated_errors'][:2]:
                                print(f"     - {err.get('command', 'Unknown')} ({err['time_difference_minutes']:.1f} min ago)")
                        
                        # End file monitoring session if active
                        if not self.disable_fs_monitor and self.active_session_id:
                            session = self.fs_monitor.end_session(self.active_session_id, {
                                'git_commit': capture
                            })
                            if session:
                                print(f"   Files changed during debugging: {len(session['files_changed'])}")
                            self.active_session_id = None
            except Exception as e:
                print(f"Git monitoring error: {e}")
            
            # Check every 30 seconds
            await asyncio.sleep(30)
    
    async def monitor_file(self, file_path: Path):
        """Monitor a file for commands to execute (for testing).
        
        Args:
            file_path: Path to file containing commands to monitor
        """
        print(f"Monitoring commands from: {file_path}")
        
        # Ensure daemon is running
        self.running = True
        
        # Set up signal handlers
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, self._signal_handler)
        
        # Start file system monitoring
        if not self.disable_fs_monitor:
            await self.fs_monitor.start_monitoring()
        
        # Start git monitoring if watch paths provided
        if self.watch_paths:
            self.git_monitor_task = asyncio.create_task(self.monitor_git())
            print(f"Monitoring git repositories in: {', '.join(str(p) for p in self.watch_paths)}")
        
        while self.running:
            if file_path.exists():
                try:
                    with open(file_path, 'r') as f:
                        commands = f.readlines()
                    
                    # Clear the file after reading
                    with open(file_path, 'w') as f:
                        f.write('')
                    
                    # Process each command
                    for command in commands:
                        command = command.strip()
                        if command:
                            print(f"\nExecuting: {command}")
                            result = await self.capture.monitor_command(command)
                            
                            if result:
                                print(f"ERROR DETECTED! Captured with {len(result['detected_patterns'])} patterns")
                                print(f"Saved to: {self.capture.storage_path}")
                                # Start file system monitoring session
                                if not self.disable_fs_monitor:
                                    self.active_session_id = self.fs_monitor.start_session({
                                        'command': command,
                                        'error': result
                                    })
                            else:
                                print("Command executed successfully")
                except Exception as e:
                    print(f"Error processing commands: {e}")
            
            await asyncio.sleep(1)
        
        # Cleanup when monitoring stops
        if not self.disable_fs_monitor:
            self.fs_monitor.stop_monitoring()
        if self.git_monitor_task:
            self.git_monitor_task.cancel()


async def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(description='KB Intelligence Daemon')
    parser.add_argument(
        '--capture-path',
        type=Path,
        help='Path to store captured errors (default: ./captured_errors.json)'
    )
    parser.add_argument(
        '--monitor-file',
        type=Path,
        help='File to monitor for commands (for testing)'
    )
    parser.add_argument(
        '--show-captures',
        action='store_true',
        help='Show recent error captures and exit'
    )
    parser.add_argument(
        '--clear-captures',
        action='store_true',
        help='Clear all captured errors and exit'
    )
    parser.add_argument(
        '--watch-paths',
        type=Path,
        nargs='+',
        help='Paths to watch for git repositories'
    )
    parser.add_argument(
        '--show-git-captures',
        action='store_true',
        help='Show recent git captures and exit'
    )
    parser.add_argument(
        '--clear-git-captures',
        action='store_true',
        help='Clear all captured git events and exit'
    )
    parser.add_argument(
        '--show-sessions',
        action='store_true',
        help='Show recent file monitoring sessions and exit'
    )
    parser.add_argument(
        '--show-timeline',
        type=str,
        metavar='SESSION_ID',
        help='Show timeline for a specific session'
    )
    parser.add_argument(
        '--clear-sessions',
        action='store_true',
        help='Clear all file monitoring sessions and exit'
    )
    parser.add_argument(
        '--disable-fs-monitor',
        action='store_true',
        help='Disable file system monitoring'
    )
    parser.add_argument(
        '--show-db-stats',
        action='store_true',
        help='Show database statistics and exit'
    )
    
    args = parser.parse_args()
    
    # Create daemon instance
    daemon = KBDaemon(
        capture_path=args.capture_path, 
        watch_paths=args.watch_paths,
        disable_fs_monitor=args.disable_fs_monitor
    )
    
    # Handle utility commands
    if args.show_captures:
        captures = daemon.capture.get_recent_captures()
        if captures:
            print(json.dumps(captures, indent=2))
        else:
            print("No captures found")
        return
    
    if args.clear_captures:
        daemon.capture.clear_captures()
        print("All captures cleared")
        return
    
    if args.show_git_captures:
        git_captures = daemon.git_capture.get_recent_captures()
        if git_captures:
            print(json.dumps(git_captures, indent=2))
        else:
            print("No git captures found")
        
        # Also show statistics
        stats = daemon.git_capture.get_statistics()
        print(f"\nGit Capture Statistics:")
        print(f"  Total captures: {stats['total_captures']}")
        print(f"  Repositories: {stats['repositories']}")
        print(f"  Correlated errors: {stats['correlated_errors']}")
        print(f"  Avg correlation window: {stats['average_correlation_window']} minutes")
        return
    
    if args.clear_git_captures:
        daemon.git_capture.clear_captures()
        print("All git captures cleared")
        return
    
    if args.show_sessions:
        sessions = daemon.fs_monitor.get_recent_sessions()
        active_sessions = daemon.fs_monitor.get_active_sessions()
        
        if active_sessions:
            print("Active Sessions:")
            print(json.dumps(active_sessions, indent=2))
            print()
        
        if sessions:
            print("Recent Sessions:")
            print(json.dumps(sessions, indent=2))
        else:
            print("No file monitoring sessions found")
        
        # Show statistics
        stats = daemon.fs_monitor.get_statistics()
        print(f"\nFile Monitoring Statistics:")
        print(f"  Total sessions: {stats['total_sessions']}")
        print(f"  Active sessions: {stats['active_sessions']}")
        print(f"  Resolved sessions: {stats['resolved_sessions']}")
        print(f"  Abandoned sessions: {stats['abandoned_sessions']}")
        print(f"  Avg files changed: {stats['average_files_changed']}")
        print(f"  Avg duration: {stats['average_duration_seconds']} seconds")
        return
    
    if args.show_timeline:
        timeline = daemon.fs_monitor.get_session_timeline(args.show_timeline)
        if timeline:
            print(f"Timeline for session {args.show_timeline}:")
            print(json.dumps(timeline, indent=2))
        else:
            print(f"No timeline found for session {args.show_timeline}")
        return
    
    if args.clear_sessions:
        daemon.fs_monitor.clear_sessions()
        print("All file monitoring sessions cleared")
        return
    
    if args.show_db_stats:
        stats = daemon.db_manager.get_statistics()
        print("Database Statistics:")
        print(f"  Total events: {stats['total_events']}")
        print(f"  Total problems: {stats['total_problems']}")
        print(f"  Active problems (24h): {stats['active_problems']}")
        print("\nEvents by type:")
        for event_type, count in stats['events_by_type'].items():
            print(f"    {event_type}: {count}")
        return
    
    # Start daemon
    if args.monitor_file:
        # Monitor a specific file for testing
        await daemon.monitor_file(args.monitor_file)
    else:
        # Normal daemon mode
        await daemon.start()


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nDaemon stopped")
        sys.exit(0)