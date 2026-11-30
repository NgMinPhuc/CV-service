"""AES-256-GCM encryption at rest for CV files, extracted text, passages, and suggestions."""

from __future__ import annotations

import base64
import binascii
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_NONCE_SIZE = 12


def _parse_key(raw_key: str | bytes) -> bytes:
    if isinstance(raw_key, bytes):
        if len(raw_key) == 32:
            return raw_key
        raise ValueError("AES-256-GCM key bytes must be exactly 32 bytes")

    stripped = raw_key.strip()
    raw_utf8 = stripped.encode("utf-8")
    if len(raw_utf8) == 32:
        return raw_utf8

    # Try hex (64 hex chars -> 32 bytes)
    if len(stripped) == 64:
        try:
            decoded_hex = bytes.fromhex(stripped)
            if len(decoded_hex) == 32:
                return decoded_hex
        except ValueError:
            pass

    # Try base64 / urlsafe base64
    for decoder in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            decoded_b64 = decoder(stripped)
            if len(decoded_b64) == 32:
                return decoded_b64
        except (binascii.Error, ValueError):
            continue

    raise ValueError(
        "CV_ENCRYPTION_KEY must be 32 UTF-8 bytes, 64 hex chars, or base64 decoding to 32 bytes"
    )


class AesGcmEncryptor:
    """Application-layer AES-256-GCM encryptor storing nonce || ciphertext+tag."""

    def __init__(self, key: str | bytes) -> None:
        self._key = _parse_key(key)
        self._aesgcm = AESGCM(self._key)

    def encrypt_bytes(self, plaintext: bytes) -> bytes:
        nonce = os.urandom(_NONCE_SIZE)
        ciphertext = self._aesgcm.encrypt(nonce, plaintext, None)
        return nonce + ciphertext

    def decrypt_bytes(self, ciphertext: bytes) -> bytes:
        if len(ciphertext) < _NONCE_SIZE + 16:
            raise ValueError("Invalid AES-GCM ciphertext: payload too short")
        nonce = ciphertext[:_NONCE_SIZE]
        body = ciphertext[_NONCE_SIZE:]
        return self._aesgcm.decrypt(nonce, body, None)

    def encrypt_text(self, plaintext: str) -> bytes:
        return self.encrypt_bytes(plaintext.encode("utf-8"))

    def decrypt_text(self, ciphertext: bytes) -> str:
        return self.decrypt_bytes(ciphertext).decode("utf-8")
