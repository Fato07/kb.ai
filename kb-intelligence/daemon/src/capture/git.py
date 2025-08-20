"""Git capture module for KB Intelligence.

This module provides functionality to capture git commits and correlate them with terminal errors.
"""

import asyncio
import json
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Dict, Optional, Any
import hashlib


class GitCapture:
    """Captures git commits and correlates with terminal errors."""
    
    def __init__(self, watch_paths: List[Path] = None, storage_path: Optional[Path] = None):
        """Initialize git capture system.
        
        Args:
            watch_paths: List of paths to monitor for git activity
            storage_path: Path to store captured git events
        """
        self.watch_paths = watch_paths or [Path.cwd()]
        self.storage_path = storage_path or Path.cwd() / "captured_git_events.json"
        self.terminal_errors_path = Path.cwd() / "captured_errors.json"
        
        # Fix commit patterns
        self.fix_patterns = [
            re.compile(r'\b(fix|fixed|fixes)\b', re.IGNORECASE),
            re.compile(r'\b(resolve|resolved|resolves)\b', re.IGNORECASE),
            re.compile(r'\b(solve|solved|solves)\b', re.IGNORECASE),
            re.compile(r'\b(close|closed|closes)\s+#\d+', re.IGNORECASE),
        ]
        
        # Load existing captures
        self.captured_events = self._load_captures()
        
    def _load_captures(self) -> List[Dict[str, Any]]:
        """Load existing git captures from storage."""
        if self.storage_path.exists():
            try:
                with open(self.storage_path, 'r') as f:
                    return json.load(f)
            except (json.JSONDecodeError, IOError):
                return []
        return []
    
    def _save_captures(self) -> None:
        """Save git captures to storage."""
        with open(self.storage_path, 'w') as f:
            json.dump(self.captured_events, f, indent=2, default=str)
    
    def _load_terminal_errors(self) -> List[Dict[str, Any]]:
        """Load recent terminal errors for correlation."""
        if self.terminal_errors_path.exists():
            try:
                with open(self.terminal_errors_path, 'r') as f:
                    return json.load(f)
            except (json.JSONDecodeError, IOError):
                return []
        return []
    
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
        errors = self._load_terminal_errors()
        correlated = []
        
        for error in errors:
            try:
                error_time = datetime.fromisoformat(error['timestamp'])
                time_diff = abs((commit_timestamp - error_time).total_seconds() / 60)
                
                if time_diff <= window_minutes:
                    correlated.append({
                        **error,
                        'time_difference_minutes': round(time_diff, 2)
                    })
            except (KeyError, ValueError):
                continue
        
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
        
        self.captured_events.append(capture)
        self._save_captures()
        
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
            
            if any(e['id'] == commit_id for e in self.captured_events):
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
        return self.captured_events[-limit:]
    
    def clear_captures(self) -> None:
        """Clear all captured git events."""
        self.captured_events.clear()
        self._save_captures()
    
    def get_statistics(self) -> Dict[str, Any]:
        """Get statistics about captured git events.
        
        Returns:
            Dictionary with capture statistics
        """
        if not self.captured_events:
            return {
                'total_captures': 0,
                'repositories': 0,
                'correlated_errors': 0,
                'average_correlation_window': 0
            }
        
        repos = set(e['repository'] for e in self.captured_events)
        total_correlated = sum(len(e['correlated_errors']) for e in self.captured_events)
        
        time_diffs = []
        for event in self.captured_events:
            for error in event['correlated_errors']:
                if 'time_difference_minutes' in error:
                    time_diffs.append(error['time_difference_minutes'])
        
        avg_window = sum(time_diffs) / len(time_diffs) if time_diffs else 0
        
        return {
            'total_captures': len(self.captured_events),
            'repositories': len(repos),
            'correlated_errors': total_correlated,
            'average_correlation_window': round(avg_window, 2)
        }