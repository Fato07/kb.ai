"""Git capture module for KB Intelligence.

This module provides functionality to capture git commits and correlate them with terminal errors.
"""

import asyncio
import json
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Dict, Optional, Any, TYPE_CHECKING
import hashlib

if TYPE_CHECKING:
    from storage.sqlite_manager import DatabaseManager

from core.event_types import EventType, capture_event


class GitCapture:
    """Captures git commits and correlates with terminal errors."""
    
    def __init__(self, watch_paths: List[Path] = None, db_manager: 'DatabaseManager' = None):
        """Initialize git capture system.
        
        Args:
            watch_paths: List of paths to monitor for git activity
            db_manager: DatabaseManager for SQLite storage
        """
        self.watch_paths = watch_paths or [Path.cwd()]
        self.db_manager = db_manager
        
        # Fix commit patterns
        self.fix_patterns = [
            re.compile(r'\b(fix|fixed|fixes)\b', re.IGNORECASE),
            re.compile(r'\b(resolve|resolved|resolves)\b', re.IGNORECASE),
            re.compile(r'\b(solve|solved|solves)\b', re.IGNORECASE),
            re.compile(r'\b(close|closed|closes)\s+#\d+', re.IGNORECASE),
        ]
        
        # Keep track of processed commits
        self.processed_commits = set()
    
    async def get_recent_commits(self, repo_path: Path, limit: int = 10) -> List[Dict[str, Any]]:
        """Get recent commits from a git repository.
        
        Args:
            repo_path: Path to the git repository
            limit: Maximum number of commits to retrieve
            
        Returns:
            List of commit dictionaries with hash, author, timestamp, and message
        """
        try:
            cmd = f"cd {repo_path} && git log --pretty=format:'%H|%an|%ae|%at|%s' -n {limit}"
            process = await asyncio.create_subprocess_shell(
                cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            stdout, stderr = await process.communicate()
            
            if process.returncode != 0:
                return []
            
            commits = []
            for line in stdout.decode('utf-8').strip().split('\n'):
                if line:
                    parts = line.split('|')
                    if len(parts) >= 5:
                        commits.append({
                            'hash': parts[0],
                            'author': parts[1],
                            'email': parts[2],
                            'timestamp': datetime.fromtimestamp(int(parts[3])).isoformat(),
                            'message': '|'.join(parts[4:])  # Handle messages with | character
                        })
            return commits
        except Exception as e:
            print(f"Error getting commits from {repo_path}: {e}")
            return []
    
    async def get_commit_diff(self, repo_path: Path, commit_hash: str) -> str:
        """Get the diff for a specific commit.
        
        Args:
            repo_path: Path to the git repository
            commit_hash: Hash of the commit to get diff for
            
        Returns:
            The commit diff as a string
        """
        try:
            cmd = f"cd {repo_path} && git show {commit_hash} --format="
            process = await asyncio.create_subprocess_shell(
                cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            stdout, stderr = await process.communicate()
            
            if process.returncode != 0:
                return ""
                
            return stdout.decode('utf-8', errors='replace')
        except Exception as e:
            print(f"Error getting diff for {commit_hash}: {e}")
            return ""
    
    def is_fix_commit(self, commit_message: str) -> bool:
        """Check if commit message indicates a fix.
        
        Args:
            commit_message: The commit message to check
            
        Returns:
            True if the message matches fix patterns, False otherwise
        """
        for pattern in self.fix_patterns:
            if pattern.search(commit_message):
                return True
        return False
    
    def find_correlated_errors(self, commit_timestamp: datetime, window_minutes: int = 30) -> List[Dict[str, Any]]:
        """Find terminal errors within time window of commit.
        
        Args:
            commit_timestamp: Timestamp of the commit
            window_minutes: Time window in minutes to search for errors
            
        Returns:
            List of correlated errors with time difference
        """
        correlated = []
        
        if self.db_manager:
            # Get errors from database
            start_time = commit_timestamp.timestamp() - (window_minutes * 60)
            end_time = commit_timestamp.timestamp() + (window_minutes * 60)
            
            # Query recent error events
            events = self.db_manager.get_recent_events(
                limit=100,
                event_type=EventType.ERROR_DETECTED
            )
            
            for event in events:
                if start_time <= event['timestamp'] <= end_time:
                    time_diff = abs((commit_timestamp.timestamp() - event['timestamp']) / 60)
                    metadata = event.get('metadata', {})
                    correlated.append({
                        'event_id': event['id'],
                        'command': metadata.get('command', 'Unknown'),
                        'timestamp': datetime.fromtimestamp(event['timestamp']).isoformat(),
                        'time_difference_minutes': round(time_diff, 2),
                        'output': metadata.get('stdout', ''),
                        'error_output': metadata.get('stderr', '')
                    })
        
        # Sort by time difference (closest first)
        return sorted(correlated, key=lambda x: x['time_difference_minutes'])
    
    async def capture_fix_commit(self, repo_path: Path, commit_data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Capture a fix commit with context.
        
        Args:
            repo_path: Path to the repository
            commit_data: Commit data dictionary
            
        Returns:
            Captured event dictionary if it's a fix commit, None otherwise
        """
        if not self.is_fix_commit(commit_data['message']):
            return None
        
        # Get commit diff
        diff = await self.get_commit_diff(repo_path, commit_data['hash'])
        
        # Find correlated errors
        commit_time = datetime.fromisoformat(commit_data['timestamp'])
        correlated_errors = self.find_correlated_errors(commit_time)
        
        # Create unique ID for this capture
        capture_id = hashlib.sha256(
            f"{repo_path}:{commit_data['hash']}".encode()
        ).hexdigest()[:16]
        
        capture = {
            'id': capture_id,
            'timestamp': datetime.now().isoformat(),
            'repository': str(repo_path),
            'commit': commit_data,
            'diff': diff[:5000],  # Limit diff size to avoid huge storage
            'correlated_errors': correlated_errors[:5],  # Limit to 5 most recent
            'fix_patterns_matched': [
                p.pattern for p in self.fix_patterns 
                if p.search(commit_data['message'])
            ]
        }
        
        # Store in database if available
        if self.db_manager:
            try:
                content = f"Git fix commit: {commit_data['hash']}\n"
                content += f"Message: {commit_data['message']}\n"
                content += f"Author: {commit_data['author']}\n"
                content += f"Repository: {repo_path}"
                
                event_data = {
                    'content': content,
                    'metadata': {
                        'repository': str(repo_path),
                        'commit': commit_data,
                        'diff_preview': diff[:1000],  # Smaller preview for metadata
                        'correlated_errors': correlated_errors,
                        'fix_patterns_matched': capture['fix_patterns_matched']
                    }
                }
                
                event_id = capture_event(
                    self.db_manager,
                    EventType.GIT_FIX_DETECTED,
                    event_data
                )
                capture['event_id'] = event_id
                
                # Mark commit as processed
                self.processed_commits.add(capture_id)
            except Exception as e:
                print(f"Failed to store git capture in database: {e}")
        
        return capture
    
    async def monitor_repository(self, repo_path: Path) -> List[Dict[str, Any]]:
        """Monitor a repository for new fix commits.
        
        Args:
            repo_path: Path to the git repository
            
        Returns:
            List of newly captured fix commits
        """
        captured = []
        
        # Get recent commits
        commits = await self.get_recent_commits(repo_path, limit=20)
        
        for commit in commits:
            # Check if already captured
            commit_id = hashlib.sha256(
                f"{repo_path}:{commit['hash']}".encode()
            ).hexdigest()[:16]
            
            if commit_id in self.processed_commits:
                continue
            
            # Try to capture if it's a fix
            result = await self.capture_fix_commit(repo_path, commit)
            if result:
                captured.append(result)
        
        return captured
    
    async def monitor_all_repositories(self) -> Dict[str, List[Dict[str, Any]]]:
        """Monitor all watched paths for git repositories.
        
        Returns:
            Dictionary mapping repository paths to captured events
        """
        results = {}
        
        for watch_path in self.watch_paths:
            # Find git repositories
            repos = []
            if watch_path.exists():
                if (watch_path / '.git').exists():
                    repos.append(watch_path)
                else:
                    # Look for git repos in subdirectories (one level deep)
                    for path in watch_path.iterdir():
                        if path.is_dir() and (path / '.git').exists():
                            repos.append(path)
            
            # Monitor each repository
            for repo in repos:
                captured = await self.monitor_repository(repo)
                if captured:
                    results[str(repo)] = captured
        
        return results
    
    def get_recent_captures(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Get most recent git event captures.
        
        Args:
            limit: Maximum number of captures to return
            
        Returns:
            List of recent git event captures
        """
        if self.db_manager:
            try:
                events = self.db_manager.get_recent_events(
                    limit=limit,
                    event_type=EventType.GIT_FIX_DETECTED
                )
                captures = []
                for event in events:
                    metadata = event.get('metadata', {})
                    captures.append({
                        'id': metadata.get('commit', {}).get('hash', '')[:16],
                        'timestamp': datetime.fromtimestamp(event['timestamp']).isoformat(),
                        'repository': metadata.get('repository', ''),
                        'commit': metadata.get('commit', {}),
                        'correlated_errors': metadata.get('correlated_errors', []),
                        'fix_patterns_matched': metadata.get('fix_patterns_matched', []),
                        'event_id': event['id']
                    })
                return captures
            except Exception as e:
                print(f"Failed to get git captures from database: {e}")
                return []
        else:
            return []
    
    def clear_captures(self) -> None:
        """Clear all captured git events."""
        if self.db_manager:
            count = self.db_manager.clear_events_by_type(EventType.GIT_FIX_DETECTED)
            print(f"Cleared {count} git fix captures from database")
            # Also clear the processed commits cache
            self.processed_commits.clear()
        else:
            print("No database manager available")
    
    def get_statistics(self) -> Dict[str, Any]:
        """Get statistics about captured git events.
        
        Returns:
            Dictionary with capture statistics
        """
        if not self.db_manager:
            return {
                'total_captures': 0,
                'repositories': 0,
                'correlated_errors': 0,
                'average_correlation_window': 0
            }
        
        # Get total git fix captures
        events = self.db_manager.get_recent_events(
            limit=1000,  # Get more for statistics
            event_type=EventType.GIT_FIX_DETECTED
        )
        
        if not events:
            return {
                'total_captures': 0,
                'repositories': 0,
                'correlated_errors': 0,
                'average_correlation_window': 0
            }
        
        # Calculate statistics
        repos = set()
        total_correlated = 0
        time_diffs = []
        
        for event in events:
            metadata = event.get('metadata', {})
            repo = metadata.get('repository', '')
            if repo:
                repos.add(repo)
            
            correlated_errors = metadata.get('correlated_errors', [])
            total_correlated += len(correlated_errors)
            
            for error in correlated_errors:
                if 'time_difference_minutes' in error:
                    time_diffs.append(error['time_difference_minutes'])
        
        avg_window = sum(time_diffs) / len(time_diffs) if time_diffs else 0
        
        return {
            'total_captures': len(events),
            'repositories': len(repos),
            'correlated_errors': total_correlated,
            'average_correlation_window': round(avg_window, 2)
        }