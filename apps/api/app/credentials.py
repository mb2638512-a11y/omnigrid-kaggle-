"""Server-side encryption for provider credentials.

A deployment must set OMNIGRID_CREDENTIAL_ENCRYPTION_KEY to a Fernet key.
Never log plaintext credentials or return decrypted credentials from API routes.
"""
import json
from cryptography.fernet import Fernet, InvalidToken

from .config import settings


def _fernet() -> Fernet:
    key = settings.credential_encryption_key
    if not key:
        raise RuntimeError("OMNIGRID_CREDENTIAL_ENCRYPTION_KEY is not configured.")
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise RuntimeError("OMNIGRID_CREDENTIAL_ENCRYPTION_KEY must be a valid Fernet key.") from exc


def encrypt_credentials(credentials: dict) -> str:
    payload = json.dumps(credentials, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return _fernet().encrypt(payload).decode("ascii")


def decrypt_credentials(ciphertext: str) -> dict:
    try:
        raw = _fernet().decrypt(ciphertext.encode("ascii"))
        value = json.loads(raw.decode("utf-8"))
    except (InvalidToken, ValueError, UnicodeDecodeError) as exc:
        raise RuntimeError("Stored provider credentials could not be decrypted; check the encryption key.") from exc
    if not isinstance(value, dict):
        raise RuntimeError("Stored provider credentials are malformed.")
    return value
