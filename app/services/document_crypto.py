"""Authenticated encryption for candidate documents stored under UPLOAD_DIR."""

from __future__ import annotations

from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings

_PREFIX = b"AGENTIC-DOC-ENC1:"


class DocumentEncryptionError(RuntimeError):
    """A document could not be encrypted or decrypted safely."""


def _fernet() -> Fernet:
    secret = get_settings().document_encryption_key
    if secret is None or not secret.get_secret_value().strip():
        raise DocumentEncryptionError(
            "DOCUMENT_ENCRYPTION_KEY is absent. Generate one with "
            "'python -m app.cli generate-encryption-key' and store it in .env."
        )
    try:
        return Fernet(secret.get_secret_value().encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise DocumentEncryptionError("DOCUMENT_ENCRYPTION_KEY is not a valid Fernet key.") from exc


def encrypt_document_bytes(plaintext: bytes) -> bytes:
    """Encrypt bytes using Fernet (AES-128-CBC + HMAC-SHA256 authentication)."""
    return _PREFIX + _fernet().encrypt(plaintext)


def decrypt_document_bytes(stored: bytes) -> bytes:
    """Decrypt encrypted content; return legacy plaintext unchanged for migration."""
    if not stored.startswith(_PREFIX):
        return stored
    try:
        return _fernet().decrypt(stored[len(_PREFIX) :])
    except (InvalidToken, DocumentEncryptionError) as exc:
        raise DocumentEncryptionError(
            "Document chiffré illisible : vérifier DOCUMENT_ENCRYPTION_KEY."
        ) from exc


def encrypt_file_in_place(path: str | Path) -> bool:
    """Encrypt an existing legacy file atomically. Return False if already encrypted."""
    target = Path(path)
    stored = target.read_bytes()
    if stored.startswith(_PREFIX):
        return False
    encrypted = encrypt_document_bytes(stored)
    temporary = target.with_name(f".{target.name}.encrypting")
    try:
        temporary.write_bytes(encrypted)
        temporary.chmod(0o600)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return True
