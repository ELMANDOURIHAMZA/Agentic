from pathlib import Path

import pytest

from app.config import get_settings
from app.services.document_crypto import (
    DocumentEncryptionError,
    decrypt_document_bytes,
    encrypt_document_bytes,
    encrypt_file_in_place,
)

PREFIX = b"AGENTIC-DOC-ENC1:"


def test_document_encryption_round_trip_and_ciphertext_hides_plaintext() -> None:
    plaintext = b"FICITIOUS CIN / candidate details / document contents"
    ciphertext = encrypt_document_bytes(plaintext)

    assert ciphertext.startswith(PREFIX)
    assert plaintext not in ciphertext
    assert decrypt_document_bytes(ciphertext) == plaintext


def test_legacy_plaintext_documents_remain_readable_until_migrated() -> None:
    plaintext = b"%PDF-1.7 legacy demonstration document"
    assert decrypt_document_bytes(plaintext) == plaintext


def test_existing_file_encryption_is_atomic_and_idempotent(tmp_path: Path) -> None:
    path = tmp_path / "candidate.pdf"
    plaintext = b"%PDF-1.7 confidential-but-fictional"
    path.write_bytes(plaintext)

    assert encrypt_file_in_place(path) is True
    encrypted = path.read_bytes()
    assert encrypted.startswith(PREFIX)
    assert plaintext not in encrypted
    assert decrypt_document_bytes(encrypted) == plaintext
    assert encrypt_file_in_place(path) is False
    assert path.read_bytes() == encrypted


def test_new_encryption_refuses_to_run_without_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOCUMENT_ENCRYPTION_KEY", "")
    get_settings.cache_clear()
    try:
        with pytest.raises(DocumentEncryptionError, match="DOCUMENT_ENCRYPTION_KEY"):
            encrypt_document_bytes(b"must not be stored in clear")
    finally:
        get_settings.cache_clear()
