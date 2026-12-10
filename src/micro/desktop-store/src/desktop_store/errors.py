"""Typed errors for the Aira Desktop local-store boundary."""

from __future__ import annotations


class DesktopStoreError(RuntimeError):
    """Base class for expected local-store failures."""


class StoreValidationError(DesktopStoreError, ValueError):
    """Raised when a public store contract receives invalid data."""


class StoreMigrationError(DesktopStoreError):
    """Raised when the database schema cannot be safely migrated."""


class StoreIntegrityError(DesktopStoreError):
    """Raised when SQLite integrity verification fails."""


class StoreConcurrencyError(DesktopStoreError):
    """Raised when a caller attempts an unsupported nested transaction."""


class CredentialBoundaryError(StoreValidationError):
    """Raised when raw credential-like data would cross into SQLite storage."""
