"""Optional authenticated encrypted-at-rest storage for Aira Desktop."""

from .vault import (
    LocalVaultError,
    VaultSession,
    VaultAuthenticationError,
    VaultIntegrityError,
    VaultValidationError,
    seal_file,
    unseal_file,
)

__all__ = [
    "LocalVaultError",
    "VaultAuthenticationError",
    "VaultIntegrityError",
    "VaultSession",
    "VaultValidationError",
    "seal_file",
    "unseal_file",
]
