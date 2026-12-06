"""Validate and verify classroom passwords with Argon2id."""

import re
from secrets import token_urlsafe
from threading import BoundedSemaphore
from unicodedata import normalize

from argon2 import PasswordHasher, Type, extract_parameters
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from .errors import ApiError, invalid_request

USERNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{2,31}")
VERIFIER_FORMAT = re.compile(
    r"\$argon2id\$v=19\$m=[0-9]+,t=[0-9]+,p=[0-9]+\$[A-Za-z0-9+/]+\$[A-Za-z0-9+/]+"
)
MAX_PASSWORD_LENGTH = 256
MEMORY_KIB = 19 * 1024
TIME_COST = 2
PARALLELISM = 1

# A small, explicit classroom blocklist. Comparisons use NFC and casefold.
BLOCKED_PASSWORDS = frozenset({
    "123456789012345", "1234567890123456", "12345678901234567890",
    "passwordpassword", "password123456789", "qwertyuiopasdfgh",
    "letmeinletmeinletmein", "correct horse battery staple",
})


def checked_username(value: object) -> str:
    username = value.strip() if isinstance(value, str) else ""
    if USERNAME.fullmatch(username) is None:
        raise invalid_request("Enter a username with 3–32 ASCII letters, digits, underscores, or hyphens.")
    return username


def normalized_password(value: object) -> str:
    if not isinstance(value, str):
        raise invalid_request("Password fields must be strings.")
    if len(value) > MAX_PASSWORD_LENGTH:
        raise ApiError(400, "password_policy", "Use no more than 256 Unicode characters.")
    password = normalize("NFC", value)
    if len(password) > MAX_PASSWORD_LENGTH:
        raise ApiError(400, "password_policy", "Use no more than 256 Unicode characters.")
    try:
        password.encode("utf-8")
    except UnicodeEncodeError:
        raise invalid_request("Password fields must contain valid Unicode text.") from None
    return password


def check_new_password(password: str, username: str) -> None:
    if len(password) < 15:
        raise ApiError(400, "password_policy", "Use at least 15 Unicode characters.")
    blocked = BLOCKED_PASSWORDS | {
        username.casefold(), "lambda-studio", "lambdastudio", "cs413", "boston university",
    }
    # Reject trivial numeric suffixes, separators, and repetitions of blocked terms.
    compact = re.sub(r"[\W\d_]+", "", password.casefold())
    blocked_compact = (re.sub(r"[\W\d_]+", "", phrase) for phrase in blocked)
    if password.casefold() in blocked or any(
        compact and word and not compact.replace(word, "") for word in blocked_compact
    ):
        raise ApiError(400, "password_policy", "Choose a less common password unrelated to your username or this course.")


def invalid_credentials() -> ApiError:
    return ApiError(401, "invalid_credentials", "Credentials could not be verified.")


class Passwords:
    def __init__(self) -> None:
        self._hasher = PasswordHasher(
            memory_cost=MEMORY_KIB, time_cost=TIME_COST, parallelism=PARALLELISM,
            salt_len=16, hash_len=32, type=Type.ID,
        )
        self._slots = BoundedSemaphore(4)
        self._dummy = self.hash(token_urlsafe(32))

    def hash(self, password: str) -> str:
        with self._slots:
            return self._hasher.hash(password)

    def verify(self, verifier: str | None, password: str) -> None:
        supported = verifier is not None and self._supported(verifier)
        candidate = verifier if supported else self._dummy
        with self._slots:
            try:
                self._hasher.verify(candidate, password)
            except VerifyMismatchError:
                raise invalid_credentials() from None
            except (InvalidHashError, VerificationError):
                if supported:
                    try:
                        self._hasher.verify(self._dummy, password)
                    except (InvalidHashError, VerificationError):
                        pass
                raise invalid_credentials() from None
        if not supported:
            raise invalid_credentials()

    def needs_rehash(self, verifier: str) -> bool:
        params = extract_parameters(verifier)
        stored = (params.memory_cost, params.time_cost, params.salt_len, params.hash_len)
        current = (MEMORY_KIB, TIME_COST, 16, 32)
        return stored != current and all(old <= new for old, new in zip(stored, current, strict=True))

    @staticmethod
    def _supported(verifier: str) -> bool:
        if len(verifier) > 512 or VERIFIER_FORMAT.fullmatch(verifier) is None:
            return False
        try:
            params = extract_parameters(verifier)
        except (InvalidHashError, ValueError):
            return False
        return (
            params.type is Type.ID and params.version == 19
            and 1 <= params.time_cost <= 6 and 1 <= params.parallelism <= 4
            and 8 * params.parallelism <= params.memory_cost <= 128 * 1024
            and 8 <= params.salt_len <= 64 and 16 <= params.hash_len <= 64
        )
