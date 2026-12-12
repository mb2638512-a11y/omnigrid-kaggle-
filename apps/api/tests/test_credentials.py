from cryptography.fernet import Fernet
import pytest

from app.config import settings
from app.credentials import decrypt_credentials, encrypt_credentials


def test_provider_credentials_are_encrypted_at_rest(monkeypatch):
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setattr(settings, "credential_encryption_key", key)
    credentials = {"api_key": "never-store-this-in-plaintext", "region": "us-east-1"}
    ciphertext = encrypt_credentials(credentials)
    assert "never-store-this-in-plaintext" not in ciphertext
    assert decrypt_credentials(ciphertext) == credentials


def test_provider_credentials_require_encryption_key(monkeypatch):
    monkeypatch.setattr(settings, "credential_encryption_key", None)
    with pytest.raises(RuntimeError):
        encrypt_credentials({"api_key": "secret"})


def test_provider_credentials_cannot_be_decrypted_with_wrong_key(monkeypatch):
    first_key = Fernet.generate_key().decode("ascii")
    monkeypatch.setattr(settings, "credential_encryption_key", first_key)
    ciphertext = encrypt_credentials({"api_key": "secret"})
    monkeypatch.setattr(settings, "credential_encryption_key", Fernet.generate_key().decode("ascii"))
    with pytest.raises(RuntimeError):
        decrypt_credentials(ciphertext)
