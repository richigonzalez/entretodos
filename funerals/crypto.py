"""Symmetric encryption for secrets and phone numbers stored in the database.

Keys, in order (the first one encrypts, all of them decrypt):

1. ``FIELD_ENCRYPTION_KEY`` and ``FIELD_ENCRYPTION_KEY_FALLBACKS``: Fernet keys of their own,
   so the Django signing key can rotate without touching stored data.
2. A key derived from ``SECRET_KEY`` and each of ``SECRET_KEY_FALLBACKS``: what every copy used
   before FIELD_ENCRYPTION_KEY existed. Values written that way stay readable.

``manage.py rotate_field_encryption`` rewrites every stored value with the first key.
"""

from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings


def _derived(secret: str) -> Fernet:
    digest = hashlib.sha256(("entretodos-fields|" + secret).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _fernet() -> MultiFernet:
    keys = [Fernet(key) for key in settings.FIELD_ENCRYPTION_KEYS]
    keys += [_derived(secret) for secret in [settings.SECRET_KEY, *settings.SECRET_KEY_FALLBACKS]]
    return MultiFernet(keys)


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode() if value else ""


def decrypt(token: str) -> str:
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        return ""


def rotate(token: str) -> str:
    """Re-encrypts a stored value with the current first key. Unreadable values come back unchanged."""
    if not token:
        return ""
    try:
        return _fernet().rotate(token.encode()).decode()
    except InvalidToken:
        return token
