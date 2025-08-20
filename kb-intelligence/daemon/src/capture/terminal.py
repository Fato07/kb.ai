"""Terminal capture module for KB Intelligence.

This module provides functionality to capture terminal commands and detect error patterns.
"""

import asyncio
import json
import re
from datetime import datetime
from collections import deque
from pathlib import Path
from typing import List, Dict, Optional, Pattern, Any, TYPE_CHECKING

if TYPE_CHECKING:
    from ..storage.sqlite_manager import DatabaseManager

from core.event_types import EventType, capture_event, determine_severity


class TerminalCapture:
    """Captures terminal commands and detects error patterns."""
    
    def __init__(self, history_size: int = 20, storage_path: Optional[Path] = None, 
                 db_manager: 'DatabaseManager' = None):
        """Initialize the terminal capture system.
        
        Args:
            history_size: Number of commands to keep in history
            storage_path: Path to store captured errors (defaults to current dir)
            db_manager: Optional DatabaseManager for SQLite storage
        """
        self.history_size = history_size
        self.command_history: deque = deque(maxlen=history_size)
        self.storage_path = storage_path or Path.cwd() / "captured_errors.json"
        self.db_manager = db_manager
        
        # Error patterns to detect
        self.error_patterns: List[Pattern] = [
            re.compile(r'\berror:\s', re.IGNORECASE),
            re.compile(r'\bError:\s'),
            re.compile(r'\bERROR:\s'),
            re.compile(r'\bexception\b', re.IGNORECASE),
            re.compile(r'\bException\b'),
            re.compile(r'\bfailed\b', re.IGNORECASE),
            re.compile(r'\bFailed\b'),
            re.compile(r'\bFAILED\b'),
            re.compile(r'Traceback \(most recent call last\)'),
            re.compile(r'at line \d+'),
            re.compile(r'File ".*", line \d+'),
        ]
        
        # No longer load from JSON - using SQLite only
        self.captured_errors = []
    
    def _load_captures(self) -> List[Dict[str, Any]]:
        """Load existing captures from storage."""
        if self.storage_path.exists():
            try:
                with open(self.storage_path, 'r') as f:
                    return json.load(f)
            except (json.JSONDecodeError, IOError):
                return []
        return []
    
    def _save_captures(self) -> None:
        """Save captures to storage."""
        with open(self.storage_path, 'w') as f:
            json.dump(self.captured_errors, f, indent=2, default=str)
    
    def add_command(self, command: str) -> None:
        """Add a command to the history.
        
        Args:
            command: The command to add to history
        """
        self.command_history.append({
            'command': command,
            'timestamp': datetime.now().isoformat()
        })
    
    def detect_error(self, output: str) -> bool:
        """Check if the output contains error patterns.
        
        Args:
            output: The terminal output to check
            
        Returns:
            True if error patterns are detected, False otherwise
        """
        for pattern in self.error_patterns:
            if pattern.search(output):
                return True
        return False
    
    def capture_error(self, command: str, output: str, error_output: str = "") -> Dict[str, Any]:
        """Capture an error with context.
        
        Args:
            command: The command that produced the error
            output: The standard output
            error_output: The error output (stderr)
            
        Returns:
            The captured error information
        """
        capture = {
            'timestamp': datetime.now().isoformat(),
            'command': command,
            'output': output,
            'error_output': error_output,
            'command_history': list(self.command_history),
            'detected_patterns': []
        }
        
        # Identify which patterns matched
        combined_output = output + error_output
        for pattern in self.error_patterns:
            if pattern.search(combined_output):
                capture['detected_patterns'].append(pattern.pattern)
        
        # Store in database if available
        if self.db_manager:
            try:
                event_data = {
                    'content': f"Command: {command}\nOutput: {combined_output}",
                    'metadata': {
                        'command': command,
                        'stdout': output,
                        'stderr': error_output,
                        'command_history': list(self.command_history),
                        'detected_patterns': capture['detected_patterns'],
                        'severity': determine_severity(combined_output)
                    }
                }
                event_id = capture_event(
                    self.db_manager,
                    EventType.ERROR_DETECTED,
                    event_data
                )
                capture['event_id'] = event_id
            except Exception as e:
                print(f"Failed to store in database: {e}")
                # Fall back to JSON storage
                self.captured_errors.append(capture)
                self._save_captures()
        else:
            # Legacy JSON storage
            self.captured_errors.append(capture)
            self._save_captures()
        
        return capture
    
    async def monitor_command(self, command: str) -> Optional[Dict[str, Any]]:
        """Execute and monitor a command for errors.
        
        Args:
            command: The command to execute and monitor
            
        Returns:
            Captured error information if error detected, None otherwise
        """
        # Add command to history before execution
        self.add_command(command)
        
        # Execute the command
        process = await asyncio.create_subprocess_shell(
            command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        
        stdout, stderr = await process.communicate()
        
        # Decode output
        stdout_str = stdout.decode('utf-8', errors='replace')
        stderr_str = stderr.decode('utf-8', errors='replace')
        
        # Check for errors in both stdout and stderr
        if self.detect_error(stdout_str) or self.detect_error(stderr_str):
            return self.capture_error(command, stdout_str, stderr_str)
        
        return None
    
    def get_recent_captures(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Get the most recent error captures.
        
        Args:
            limit: Maximum number of captures to return
            
        Returns:
            List of recent error captures
        """
        if self.db_manager:
            try:
                # Get recent error events from database
                events = self.db_manager.get_recent_events(
                    limit=limit,
                    event_type=EventType.ERROR_DETECTED
                )
                # Convert to legacy format for compatibility
                captures = []
                for event in events:
                    metadata = event.get('metadata', {})
                    captures.append({
                        'timestamp': datetime.fromtimestamp(event['timestamp']).isoformat(),
                        'command': metadata.get('command', ''),
                        'output': metadata.get('stdout', ''),
                        'error_output': metadata.get('stderr', ''),
                        'command_history': metadata.get('command_history', []),
                        'detected_patterns': metadata.get('detected_patterns', []),
                        'event_id': event['id']
                    })
                return captures
            except Exception as e:
                print(f"Failed to get captures from database: {e}")
                # Fall back to JSON storage
                return self.captured_errors[-limit:]
        else:
            return self.captured_errors[-limit:]
    
    def clear_history(self) -> None:
        """Clear the command history."""
        self.command_history.clear()
    
    def clear_captures(self) -> None:
        """Clear all captured errors."""
        self.captured_errors.clear()
        self._save_captures()