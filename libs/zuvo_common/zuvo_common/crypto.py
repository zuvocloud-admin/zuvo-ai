"""Fernet encryption helpers for optional per-WABA Meta access tokens.

Matches the SHA-256 -> URL-safe base64 key derivation from Repo A so previously
encrypted tokens remain readable when migrating to the unified platform.
"""
from __future__ import annotations

import base64
import hashlib
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken


def _fernet_for(seed: str) -> Fernet:
    if not seed:
        raise ValueError("encryption key seed is required")
    key = base64.urlsafe_b64encode(hashlib.sha256(seed.encode("utf-8")).digest())
    return Fernet(key)


def encrypt_secret(seed: str, plaintext: str) -> str:
    return _fernet_for(seed).encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(seed: str, ciphertext: Optional[str]) -> Optional[str]:
    if not ciphertext or not seed:
        return None
    try:
        return _fernet_for(seed).decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken:
        return None
