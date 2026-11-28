"""Application-level encryption for secrets stored in the database.

``EncryptedString`` is a transparent SQLAlchemy column type: values are
Fernet-encrypted on write and decrypted on read. Legacy plaintext values (no
``enc:v1:`` prefix) are returned as-is and get encrypted the next time they are
written, so it can be applied to existing columns without a data migration.

Key: DATA_ENCRYPTION_KEY (a Fernet key, ``Fernet.generate_key()``). If unset, a
key is derived from SECRET_KEY — acceptable for development, but rotating
SECRET_KEY would then make stored secrets unreadable, so set a dedicated key in
production.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import os
from functools import lru_cache
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.types import Text, TypeDecorator

logger = logging.getLogger(__name__)

PREFIX = "enc:v1:"


@lru_cache(maxsize=1)
def _fernet() -> Fernet:
    from app.core.config import settings

    raw_key = (os.getenv("DATA_ENCRYPTION_KEY") or "").strip()
    if raw_key:
        return Fernet(raw_key.encode("utf-8"))
    if settings.is_production_like:
        logger.warning("DATA_ENCRYPTION_KEY not set; deriving encryption key from SECRET_KEY.")
    derived = hashlib.sha256(("lexflow-data-key:" + settings.SECRET_KEY).encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(derived))


def encrypt_value(value: Optional[str]) -> Optional[str]:
    if value is None or value == "" or str(value).startswith(PREFIX):
        return value
    token = _fernet().encrypt(str(value).encode("utf-8")).decode("ascii")
    return PREFIX + token


def decrypt_value(value: Optional[str]) -> Optional[str]:
    if value is None or not str(value).startswith(PREFIX):
        return value
    try:
        return _fernet().decrypt(str(value)[len(PREFIX):].encode("ascii")).decode("utf-8")
    except InvalidToken:
        logger.error("Failed to decrypt stored secret (wrong DATA_ENCRYPTION_KEY?)")
        return None


class EncryptedString(TypeDecorator):
    impl = Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return encrypt_value(value)

    def process_result_value(self, value, dialect):
        return decrypt_value(value)
