"""Tests for AES-256-GCM encryption and PII-safe structured JSON logging."""

from __future__ import annotations

import base64
import json
import logging
import os

import pytest
from cryptography.exceptions import InvalidTag

from cv_service.infrastructure.crypto import AesGcmEncryptor
from cv_service.infrastructure.logging import JsonFormatter


def test_aes_gcm_roundtrip_text_and_bytes() -> None:
    enc = AesGcmEncryptor("dev-insecure-32-byte-key-replace")
    secret_text = "Confidential CV text with unicode: Tiếng Việt"
    ct1 = enc.encrypt_text(secret_text)
    ct2 = enc.encrypt_text(secret_text)

    assert ct1 != ct2  # unique random nonces
    assert b"Confidential" not in ct1
    assert enc.decrypt_text(ct1) == secret_text
    assert enc.decrypt_text(ct2) == secret_text

    raw = b"\x00\x01\x02binary-pdf-bytes\xff"
    assert enc.decrypt_bytes(enc.encrypt_bytes(raw)) == raw


def test_aes_gcm_key_formats() -> None:
    key_bytes = os.urandom(32)
    enc_hex = AesGcmEncryptor(key_bytes.hex())
    enc_b64 = AesGcmEncryptor(base64.b64encode(key_bytes).decode("ascii"))
    ct = enc_hex.encrypt_text("hello")
    assert enc_b64.decrypt_text(ct) == "hello"

    with pytest.raises(ValueError, match="32"):
        AesGcmEncryptor("too-short")


def test_aes_gcm_tamper_detection() -> None:
    enc = AesGcmEncryptor("dev-insecure-32-byte-key-replace")
    ct = bytearray(enc.encrypt_text("sensitive"))
    ct[-1] ^= 0xFF
    with pytest.raises(InvalidTag):
        enc.decrypt_text(bytes(ct))


def test_json_logger_redacts_forbidden_pii_fields() -> None:
    formatter = JsonFormatter()
    record = logging.LogRecord(
        name="cv_service.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="cv_uploaded",
        args=(),
        exc_info=None,
    )
    record.cv_id = "cv-123"
    record.raw_text = "John Doe john@example.com"
    record.email = "john@example.com"

    parsed = json.loads(formatter.format(record))
    assert parsed["cv_id"] == "cv-123"
    assert parsed["raw_text"] == "[REDACTED]"
    assert parsed["email"] == "[REDACTED]"
    assert "john@example.com" not in json.dumps(parsed)
