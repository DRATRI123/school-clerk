"""Field-level encryption for sensitive personal data (Aadhaar, PAN, bank).

Values are encrypted with Fernet (AES-128-CBC + HMAC-SHA256) before they
reach the database, so database dumps, backups and revision history never
contain them in clear text. Keys can be rotated by listing the new key first
in ``SCP_FIELD_ENCRYPTION_KEY`` (comma-separated); old keys still decrypt.
"""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from sqlalchemy import String, TypeDecorator

_fernet: MultiFernet | None = None


def configure_encryption(keys: str) -> None:
    global _fernet
    _fernet = MultiFernet([Fernet(k.strip().encode()) for k in keys.split(",") if k.strip()])


def _f() -> MultiFernet:
    if _fernet is None:
        raise RuntimeError("Field encryption is not configured")
    return _fernet


def encrypt(value: str | None) -> str | None:
    if value is None or value == "":
        return value
    return _f().encrypt(value.encode()).decode()


def decrypt(token: str | None) -> str | None:
    if token is None or token == "":
        return token
    try:
        return _f().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise ValueError("Cannot decrypt sensitive field (wrong key?)") from exc


class EncryptedString(TypeDecorator):
    """Transparent encrypt-on-write / decrypt-on-read column type."""

    impl = String
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return encrypt(value)

    def process_result_value(self, value, dialect):
        return decrypt(value)


def mask(value: str | None, visible: int = 4) -> str | None:
    """XXXX-XXXX-1234 style masking for display and logs."""
    if not value:
        return value
    clean = str(value)
    if len(clean) <= visible:
        return "•" * len(clean)
    return "•" * (len(clean) - visible) + clean[-visible:]
