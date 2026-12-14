"""Typed domain exceptions for Official Gazette collection, storage, and LLM extraction."""

from __future__ import annotations


class SourceError(Exception):
    """Base error for gazette source operations."""


class SourceAuthError(SourceError):
    """Authentication against an official gazette or LLM portal failed or was rejected."""


class SourceUnavailableError(SourceError):
    """External portal or LLM provider timed out or returned transient errors."""


class SourceFormatError(SourceError):
    """Downloaded edition bundle or XML payload violated expected structure or bounds."""


class StorageIntegrityError(Exception):
    """Object storage detected a hash mismatch or corrupted archived artifact."""


class BudgetExceededError(Exception):
    """Daily or monthly LLM inference spend cap has been reached."""
