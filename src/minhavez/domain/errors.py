"""Typed domain exceptions for Official Gazette collection and archival."""

from __future__ import annotations


class SourceError(Exception):
    """Base error for gazette source operations."""


class SourceAuthError(SourceError):
    """Authentication against an official gazette portal failed or expired."""


class SourceUnavailableError(SourceError):
    """Official gazette portal timed out or returned transient 5xx responses."""


class SourceFormatError(SourceError):
    """Downloaded edition bundle or XML payload violated expected structure or bounds."""


class StorageIntegrityError(Exception):
    """Object storage detected a hash mismatch or corrupted archived artifact."""
