"""Unified event types for KB Intelligence.

This module defines standard event types and provides a unified interface
for capturing events across different modules.
"""

from typing import Dict, Optional, Any
from datetime import datetime


class EventType:
    """Standard event types used across KB Intelligence."""
    
    # Terminal and command events
    COMMAND_EXECUTED = 'command_executed'
    ERROR_DETECTED = 'error_detected'
    
    # Git events
    GIT_COMMIT = 'git_commit'
    GIT_FIX_DETECTED = 'git_fix_detected'
    GIT_MERGE = 'git_merge'
    
    # File system events
    FILE_MODIFIED = 'file_modified'
    FILE_CREATED = 'file_created'
    FILE_DELETED = 'file_deleted'
    FILE_RENAMED = 'file_renamed'
    FILE_MOVED = 'file_moved'
    
    # Clipboard events
    CLIPBOARD_CHANGE = 'clipboard_change'
    
    # Network events
    NETWORK_REQUEST = 'network_request'
    NETWORK_ERROR = 'network_error'
    
    # Display events
    DISPLAY_CAPTURE = 'display_capture'
    SCREENSHOT_TAKEN = 'screenshot_taken'
    
    # System events
    SYSTEM_ERROR = 'system_error'
    PERFORMANCE_ISSUE = 'performance_issue'


class EventSeverity:
    """Event severity levels."""
    
    LOW = 'low'
    MEDIUM = 'medium'
    HIGH = 'high'
    CRITICAL = 'critical'


def create_event(event_type: str, content: str, metadata: Optional[Dict] = None) -> Dict[str, Any]:
    """Create a standardized event dictionary.
    
    Args:
        event_type: Type of event (use EventType constants)
        content: Main content of the event
        metadata: Additional metadata
        
    Returns:
        Standardized event dictionary
    """
    return {
        'type': event_type,
        'content': content,
        'timestamp': datetime.now().timestamp(),
        'metadata': metadata or {}
    }


def capture_event(db_manager, event_type: str, data: Dict[str, Any]) -> int:
    """Unified event capture interface.
    
    Args:
        db_manager: DatabaseManager instance
        event_type: Type of event (use EventType constants)
        data: Event data with 'content' and optional 'metadata'
        
    Returns:
        Event ID from database
    """
    event_id = db_manager.store_event(
        event_type=event_type,
        content=data.get('content', ''),
        metadata=data.get('metadata', {})
    )
    
    # If this is an error event, try to detect/create a problem
    if event_type in [EventType.ERROR_DETECTED, EventType.SYSTEM_ERROR, 
                      EventType.NETWORK_ERROR]:
        try:
            db_manager.find_or_create_problem(event_id, data.get('content', ''))
        except Exception as e:
            # Log but don't fail the event capture
            print(f"Problem detection failed: {e}")
    
    return event_id


def determine_severity(content: str) -> str:
    """Determine event severity based on content.
    
    Args:
        content: Event content to analyze
        
    Returns:
        Severity level (EventSeverity constant)
    """
    content_lower = content.lower()
    
    # Critical patterns
    if any(pattern in content_lower for pattern in [
        'critical', 'fatal', 'emergency', 'kernel panic', 'segmentation fault'
    ]):
        return EventSeverity.CRITICAL
    
    # High severity patterns
    if any(pattern in content_lower for pattern in [
        'error', 'exception', 'failed', 'failure', 'crash'
    ]):
        return EventSeverity.HIGH
    
    # Medium severity patterns
    if any(pattern in content_lower for pattern in [
        'warning', 'warn', 'deprecated', 'timeout'
    ]):
        return EventSeverity.MEDIUM
    
    # Default to low
    return EventSeverity.LOW