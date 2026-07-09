"""Single-user PIN auth. PBKDF2 hash stored in settings.json; in-memory sessions."""

import hashlib
import secrets
import time

SESSIONS: dict[str, float] = {}
TTL_SECONDS = 30 * 60  # auto-lock after 30 minutes idle


def hash_pin(pin: str, salt_hex: str | None = None) -> tuple[str, str]:
    salt_hex = salt_hex or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt_hex), 200_000).hex()
    return salt_hex, digest


def verify_pin(pin: str, salt_hex: str, expected_hex: str) -> bool:
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt_hex), 200_000).hex()
    return secrets.compare_digest(digest, expected_hex)


def new_session() -> str:
    now = time.time()
    # Sweep expired tokens so the in-memory store does not grow unbounded across
    # many logins (they are otherwise only pruned lazily when re-accessed).
    for tok in [t for t, exp in SESSIONS.items() if exp < now]:
        SESSIONS.pop(tok, None)
    token = secrets.token_urlsafe(32)
    SESSIONS[token] = now + TTL_SECONDS
    return token


def session_valid(token: str | None) -> bool:
    if not token:
        return False
    expires = SESSIONS.get(token)
    if not expires or expires < time.time():
        SESSIONS.pop(token, None)
        return False
    SESSIONS[token] = time.time() + TTL_SECONDS  # sliding expiry
    return True


def drop_session(token: str | None) -> None:
    if token:
        SESSIONS.pop(token, None)
