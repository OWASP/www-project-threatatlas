"""
Fernet symmetric encryption for AI provider API keys.

The Fernet key is derived from the application SECRET_KEY using PBKDF2HMAC so
no additional environment variable is required.  The raw key is NEVER returned
by any API endpoint; callers use mask_api_key() for display.
"""
import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from app.config import PUBLIC_DEFAULT_KEY, settings


def _get_fernet(secret_key: str) -> Fernet:
    secret = secret_key.encode()
    # Deterministic salt derived from secret — no extra env var needed
    salt = hashlib.sha256(secret).digest()[:16]
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=100_000,
    )
    key = base64.urlsafe_b64encode(kdf.derive(secret))
    return Fernet(key)


_fernet: MultiFernet | None = None


def _fernet_instance() -> MultiFernet:
    global _fernet
    if _fernet is None:
        # Same scheme as app/auth/secrets.py: the public default is read-only.
        _fernet = MultiFernet([_get_fernet(settings.secret_key), _get_fernet(PUBLIC_DEFAULT_KEY)])
    return _fernet


class DecryptionError(ValueError):
    """Stored secret can't be decrypted (SECRET_KEY rotated or data corrupt)."""

def encrypt_api_key(plaintext: str) -> bytes:
    return _fernet_instance().encrypt(plaintext.encode())


def decrypt_api_key(ciphertext: bytes) -> str:
    try:
        return _fernet_instance().decrypt(ciphertext).decode()
    except InvalidToken as exc:
        raise DecryptionError("Stored AI API key can't be decrypted; re-enter it in Settings.") from exc


def mask_api_key(plaintext: str) -> str:
    """Return a display-safe masked version, e.g. 'sk-abc...****'."""
    if len(plaintext) <= 8:
        return "****"
    return plaintext[:3] + "...****"
