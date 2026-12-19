"""Passwords, session tokens and login rate limiting. No web or database code here."""
import hashlib
import hmac
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

SESSION_COOKIE_NAME = "crm_session"
CSRF_HEADER_NAME = "X-CSRF-Token"
SESSION_LIFETIME_SECONDS = 8 * 60 * 60
MINIMUM_PASSWORD_LENGTH = 12

password_hasher = PasswordHasher()
# Verified when the username is unknown, so a miss costs the same time as a wrong password.
UNKNOWN_USER_HASH = password_hasher.hash(secrets.token_urlsafe(32))


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def password_matches(password_hash: str | None, password: str) -> bool:
    """False for an unknown user (password_hash None), after the same argon2 work."""
    try:
        password_hasher.verify(password_hash or UNKNOWN_USER_HASH, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False
    return password_hash is not None


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_digest(token: str) -> str:
    """What the database stores for a session token: SHA-256, hex."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def tokens_equal(expected: str, supplied: str | None) -> bool:
    return supplied is not None and hmac.compare_digest(expected.encode("utf-8"), supplied.encode("utf-8"))


class LoginRateLimiter:
    """Counts failed logins per username and per client within a sliding window.

    In memory: the CRM runs as one local process. shortcut: limits reset on restart
    and are not shared between processes; move to the database if the CRM ever
    runs more than one worker.
    """

    def __init__(
        self,
        per_username: int = 5,
        per_client: int = 20,
        window_seconds: float = 15 * 60,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limits = {"username": per_username, "client": per_client}
        self.window_seconds = window_seconds
        self.clock = clock
        self.failures: dict[tuple[str, str], deque[float]] = {}
        self.lock = threading.Lock()

    def keys_for(self, username: str, client: str) -> list[tuple[str, str]]:
        return [("username", username.lower()), ("client", client)]

    def recent_failures(self, limiter_key: tuple[str, str], moment: float) -> deque[float]:
        stamps = self.failures.setdefault(limiter_key, deque())
        while stamps and moment - stamps[0] > self.window_seconds:
            stamps.popleft()
        return stamps

    def is_blocked(self, username: str, client: str) -> bool:
        with self.lock:
            moment = self.clock()
            return any(
                len(self.recent_failures(limiter_key, moment)) >= self.limits[limiter_key[0]]
                for limiter_key in self.keys_for(username, client)
            )

    def record_failure(self, username: str, client: str) -> None:
        with self.lock:
            moment = self.clock()
            for limiter_key in self.keys_for(username, client):
                self.recent_failures(limiter_key, moment).append(moment)

    def record_success(self, username: str) -> None:
        with self.lock:
            self.failures.pop(("username", username.lower()), None)
