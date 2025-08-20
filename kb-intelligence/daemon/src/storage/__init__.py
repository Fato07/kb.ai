"""Storage module for KB Intelligence.

This module provides database storage functionality for captured events,
problems, solutions, and their correlations.
"""

from .sqlite_manager import DatabaseManager

__all__ = ['DatabaseManager']