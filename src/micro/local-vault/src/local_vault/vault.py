"""Optional authenticated encrypted-at-rest container for Aira-managed local files."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from argon2.low_level import Type, hash_secret_raw
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_MAGIC = b"AIRA-LOCAL-VAULT\x00"
_VERSION = 1
_SALT_BYTES = 16
_NONCE_BYTES = 12
_KEY_BYTES = 32
_TIME_COST = 3
_MEMORY_COST_KIB = 64 * 1024
_PARALLELISM = 1


class LocalVaultError(RuntimeError):
    """Base class for expected encrypted local-vault failures."""


class VaultValidationError(LocalVaultError, ValueError):
    """Raised when a local-vault public contract receives invalid input."""


class VaultAuthenticationError(LocalVaultError):
    """Raised when a password/PIN cannot authenticate an encrypted container."""


class VaultIntegrityError(LocalVaultError):
    """Raised when encrypted local-vault storage cannot be read or written safely."""


def _restrict_owner_permissions(path: Path, mode: int = 0o600) -> None:
    if os.name != "posix" or not path.exists():
        return
    try:
        os.chmod(path, mode)
    except OSError as exc:
        raise VaultIntegrityError("could not secure local encrypted data permissions") from exc


def _regular_file(path: str | Path, *, purpose: str) -> Path:
    value = Path(path).expanduser()
    if not value.exists() or not value.is_file() or value.is_symlink():
        raise VaultValidationError(f"{purpose} must be a regular local file")
    return value.resolve(strict=True)


def _output_file(path: str | Path, *, purpose: str) -> Path:
    raw_value = Path(path).expanduser()
    if raw_value.is_symlink():
        raise VaultIntegrityError(f"refusing to replace symbolic-link {purpose}")
    value = raw_value.resolve()
    value.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    return value


def _derive_key(password: str, salt: bytes) -> bytes:
    if not isinstance(password, str) or len(password) < 4 or len(password) > 1024:
        raise VaultValidationError("local encryption password or PIN must be between 4 and 1024 characters")
    try:
        return hash_secret_raw(
            secret=password.encode("utf-8"),
            salt=salt,
            time_cost=_TIME_COST,
            memory_cost=_MEMORY_COST_KIB,
            parallelism=_PARALLELISM,
            hash_len=_KEY_BYTES,
            type=Type.ID,
        )
    except Exception as exc:
        raise VaultIntegrityError("could not derive local encryption key") from exc


def _atomic_write(target: Path, payload: bytes) -> None:
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    temporary = Path(temporary_name)
    try:
        _restrict_owner_permissions(temporary)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
        _restrict_owner_permissions(target)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise VaultIntegrityError("could not atomically write encrypted local data") from exc


class VaultSession:
    """A finite in-memory key session for one encrypted local database container."""

    def __init__(self, salt: bytes, key: bytearray) -> None:
        self._salt = salt
        self._key = key

    @classmethod
    def create(cls, password: str) -> "VaultSession":
        salt = os.urandom(_SALT_BYTES)
        derived = _derive_key(password, salt)
        try:
            return cls(salt, bytearray(derived))
        finally:
            derived = None

    @classmethod
    def open(cls, source: str | Path, password: str) -> "VaultSession":
        encrypted_path = _regular_file(source, purpose="encrypted local database")
        try:
            payload = encrypted_path.read_bytes()
        except OSError as exc:
            raise VaultIntegrityError("could not read encrypted local data") from exc
        salt, _nonce, _header, _ciphertext = _container_parts(payload)
        derived = _derive_key(password, salt)
        try:
            return cls(salt, bytearray(derived))
        finally:
            derived = None

    def _active_key(self) -> bytes:
        if not self._key:
            raise VaultAuthenticationError("the local encrypted-data session is locked")
        return bytes(self._key)

    def seal_file(self, source: str | Path, destination: str | Path) -> Path:
        plaintext_path = _regular_file(source, purpose="encryption source")
        encrypted_path = _output_file(destination, purpose="encryption destination")
        try:
            plaintext = plaintext_path.read_bytes()
            nonce = os.urandom(_NONCE_BYTES)
            header = _MAGIC + bytes([_VERSION]) + self._salt + nonce
            ciphertext = AESGCM(self._active_key()).encrypt(nonce, plaintext, header)
            _atomic_write(encrypted_path, header + ciphertext)
            return encrypted_path
        except OSError as exc:
            raise VaultIntegrityError("could not encrypt local data") from exc
        finally:
            plaintext = None

    def unseal_file(self, source: str | Path, destination: str | Path) -> Path:
        encrypted_path = _regular_file(source, purpose="encrypted local database")
        plaintext_path = _output_file(destination, purpose="decrypted local database")
        try:
            payload = encrypted_path.read_bytes()
        except OSError as exc:
            raise VaultIntegrityError("could not read encrypted local data") from exc
        salt, nonce, header, ciphertext = _container_parts(payload)
        if salt != self._salt:
            raise VaultAuthenticationError("the encrypted local database belongs to another unlock session")
        try:
            plaintext = AESGCM(self._active_key()).decrypt(nonce, ciphertext, header)
        except InvalidTag as exc:
            raise VaultAuthenticationError("the supplied password or PIN could not unlock local encrypted data") from exc
        _atomic_write(plaintext_path, plaintext)
        plaintext = None
        return plaintext_path

    def lock(self) -> None:
        for index in range(len(self._key)):
            self._key[index] = 0
        self._key.clear()
        self._salt = b""


def _container_parts(payload: bytes) -> tuple[bytes, bytes, bytes, bytes]:
    minimum = len(_MAGIC) + 1 + _SALT_BYTES + _NONCE_BYTES + 16
    if len(payload) < minimum or not payload.startswith(_MAGIC):
        raise VaultIntegrityError("encrypted local data has an invalid format")
    version_offset = len(_MAGIC)
    if payload[version_offset] != _VERSION:
        raise VaultIntegrityError("encrypted local data format is unsupported")
    salt_start = version_offset + 1
    nonce_start = salt_start + _SALT_BYTES
    header_end = nonce_start + _NONCE_BYTES
    return payload[salt_start:nonce_start], payload[nonce_start:header_end], payload[:header_end], payload[header_end:]


def seal_file(source: str | Path, destination: str | Path, password: str) -> Path:
    """Argon2id-derive an in-memory key and atomically encrypt a regular local file."""
    plaintext_path = _regular_file(source, purpose="encryption source")
    encrypted_path = _output_file(destination, purpose="encryption destination")
    try:
        plaintext = plaintext_path.read_bytes()
        salt = os.urandom(_SALT_BYTES)
        nonce = os.urandom(_NONCE_BYTES)
        key = _derive_key(password, salt)
        header = _MAGIC + bytes([_VERSION]) + salt + nonce
        ciphertext = AESGCM(key).encrypt(nonce, plaintext, header)
        _atomic_write(encrypted_path, header + ciphertext)
        return encrypted_path
    except OSError as exc:
        raise VaultIntegrityError("could not encrypt local data") from exc
    finally:
        key = None
        plaintext = None


def unseal_file(source: str | Path, destination: str | Path, password: str) -> Path:
    """Authenticate and atomically decrypt a local-vault container without persisting its key."""
    encrypted_path = _regular_file(source, purpose="encrypted local database")
    plaintext_path = _output_file(destination, purpose="decrypted local database")
    try:
        payload = encrypted_path.read_bytes()
    except OSError as exc:
        raise VaultIntegrityError("could not read encrypted local data") from exc
    salt, nonce, header, ciphertext = _container_parts(payload)
    key = _derive_key(password, salt)
    try:
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, header)
    except InvalidTag as exc:
        raise VaultAuthenticationError("the supplied password or PIN could not unlock local encrypted data") from exc
    finally:
        key = None
    _atomic_write(plaintext_path, plaintext)
    plaintext = None
    return plaintext_path
