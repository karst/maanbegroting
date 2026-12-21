"""Password, 2FA and token primitives. No web or database code."""

import base64
import hashlib
import hmac
import secrets
import time

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.fernet import Fernet, InvalidToken

_hasher = PasswordHasher()  # Argon2id
_TOTP_SECONDS = 30


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def matching_totp_step(secret: str, code: str) -> int | None:
    """The time step a code belongs to, allowing one step of clock drift either way."""
    current = int(time.time()) // _TOTP_SECONDS
    totp = pyotp.TOTP(secret)
    for step in (current, current - 1, current + 1):
        if hmac.compare_digest(totp.at(step * _TOTP_SECONDS).encode(), code.encode()):
            return step
    return None


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """Enough for random 256-bit tokens; never use it for passwords."""
    return hashlib.sha256(token.encode()).hexdigest()


def new_recovery_codes(count: int = 10) -> list[str]:
    def code() -> str:
        text = base64.b32encode(secrets.token_bytes(10)).decode().lower()
        return "-".join(text[i : i + 4] for i in range(0, 16, 4))

    return [code() for _ in range(count)]


class Vault:
    """Encryption and keyed hashing with keys derived from APP_SECRET_KEY."""

    def __init__(self, app_secret_key: str):
        def derive(purpose: str) -> bytes:
            return hmac.digest(app_secret_key.encode(), purpose.encode(), "sha256")

        self._fernet = Fernet(base64.urlsafe_b64encode(derive("encryption")))
        self._recovery_key = derive("recovery-codes")

    def encrypt(self, text: str) -> bytes:
        return self._fernet.encrypt(text.encode())

    def decrypt(self, token: bytes, max_age_seconds: int | None = None) -> str:
        """Raises ValueError when tampered with, too old, or made with another key."""
        try:
            return self._fernet.decrypt(token, ttl=max_age_seconds).decode()
        except InvalidToken:
            raise ValueError("invalid or expired token") from None

    def hash_recovery_code(self, code: str) -> str:
        normalized = "".join(c for c in code.lower() if c.isalnum())
        return hmac.new(self._recovery_key, normalized.encode(), "sha256").hexdigest()
