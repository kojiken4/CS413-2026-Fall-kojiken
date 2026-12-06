"""Keep process-local session, CSRF and throttling state."""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from hashlib import sha256
from hmac import compare_digest
from math import ceil
from secrets import token_urlsafe
from threading import Lock
from time import sleep

from .errors import ApiError

TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
IDLE_SECONDS = 30 * 60
SESSION_SECONDS = 12 * 60 * 60
CSRF_SECONDS = 15 * 60
MAX_CONTEXTS = 1024
MAX_SESSIONS = 1024
ATTEMPT_WINDOW = 60
CLIENT_ATTEMPTS = 30
ACCOUNT_ATTEMPTS = 5
ACCOUNT_DELAY = 0.25
MAX_ATTEMPT_KEYS = 2048


def csrf_failed() -> ApiError:
    return ApiError(403, "csrf_failed", "Request could not be verified.")


def authentication_required() -> ApiError:
    return ApiError(401, "authentication_required", "Sign in to continue.")


def _digest(value: str | None) -> bytes:
    if value is None or TOKEN.fullmatch(value) is None:
        return b""
    return sha256(value.encode("ascii")).digest()


@dataclass(frozen=True, slots=True)
class Proof:
    session: str | None = field(repr=False)
    context: str | None = field(repr=False)
    csrf_token: str | None = field(repr=False)


@dataclass(frozen=True, slots=True)
class IssuedToken:
    csrf_token: str = field(repr=False)
    session: str | None = field(default=None, repr=False)
    context: str | None = field(default=None, repr=False)


@dataclass(slots=True)
class _Csrf:
    token: str = field(repr=False)
    expires: float

    def matches(self, value: str | None, now: float) -> bool:
        return (
            value is not None and TOKEN.fullmatch(value) is not None
            and now < self.expires and compare_digest(self.token, value)
        )


@dataclass(slots=True)
class _Session:
    account_id: str
    created: float
    last_activity: float
    csrf: _Csrf

    def expired(self, now: float) -> bool:
        return now - self.created >= SESSION_SECONDS or now - self.last_activity >= IDLE_SECONDS


class SessionState:
    """The authentication service holds its lock around calls to this store."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._sessions: dict[bytes, _Session] = {}
        self._contexts: dict[bytes, _Csrf] = {}

    def _session(self, cookie: str | None) -> _Session | None:
        key = _digest(cookie)
        session = self._sessions.get(key)
        if session is not None and session.expired(self._clock()):
            del self._sessions[key]
            return None
        return session

    @staticmethod
    def _new_csrf(now: float) -> _Csrf:
        return _Csrf(token_urlsafe(32), now + CSRF_SECONDS)

    def bootstrap(self, proof: Proof) -> IssuedToken:
        now = self._clock()
        session = self._session(proof.session)
        if session is not None:
            if session.csrf.expires <= now:
                session.csrf = self._new_csrf(now)
            return IssuedToken(session.csrf.token)

        self._contexts = {key: item for key, item in self._contexts.items() if item.expires > now}
        key = _digest(proof.context)
        if key in self._contexts:
            return IssuedToken(self._contexts[key].token)
        raw_context = token_urlsafe(32)
        if len(self._contexts) >= MAX_CONTEXTS:
            del self._contexts[next(iter(self._contexts))]
        csrf = self._new_csrf(now)
        self._contexts[_digest(raw_context)] = csrf
        return IssuedToken(csrf.token, context=raw_context)

    def require_csrf(self, proof: Proof, *, authenticated: bool = False) -> None:
        session = self._session(proof.session)
        if session is None and authenticated:
            raise authentication_required()
        csrf = session.csrf if session is not None else self._contexts.get(_digest(proof.context))
        if csrf is None or not csrf.matches(proof.csrf_token, self._clock()):
            raise csrf_failed()

    def require_account(self, cookie: str | None) -> str:
        session = self._session(cookie)
        if session is None:
            raise authentication_required()
        session.last_activity = self._clock()
        return session.account_id

    def revoke(self, proof: Proof) -> None:
        self._sessions.pop(_digest(proof.session), None)
        self._contexts.pop(_digest(proof.context), None)

    def issue(self, account_id: str, proof: Proof, *, revoke_other: bool = False) -> IssuedToken:
        self.revoke(proof)
        now = self._clock()
        self._sessions = {
            key: item for key, item in self._sessions.items()
            if not item.expired(now) and not (revoke_other and item.account_id == account_id)
        }
        if len(self._sessions) >= MAX_SESSIONS:
            del self._sessions[next(iter(self._sessions))]
        cookie = token_urlsafe(32)
        csrf = self._new_csrf(now)
        self._sessions[_digest(cookie)] = _Session(account_id, now, now, csrf)
        return IssuedToken(csrf.token, session=cookie)


@dataclass(slots=True)
class _Attempts:
    count: int
    expires: float


class AttemptLimiter:
    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._lock = Lock()
        self._clients: dict[tuple[str, str], _Attempts] = {}
        self._accounts: dict[tuple[str, str], _Attempts] = {}

    @staticmethod
    def _window(windows: dict[tuple[str, str], _Attempts], key: tuple[str, str], now: float) -> _Attempts:
        window = windows.get(key)
        if window is not None and window.expires > now:
            return window
        windows.pop(key, None)
        while windows:
            oldest = next(iter(windows))
            if windows[oldest].expires > now:
                break
            del windows[oldest]
        if len(windows) >= MAX_ATTEMPT_KEYS:
            del windows[next(iter(windows))]
        window = _Attempts(0, now + ATTEMPT_WINDOW)
        windows[key] = window
        return window

    def check(self, action: str, client: str, account: str) -> None:
        with self._lock:
            now = self._clock()
            network = self._window(self._clients, (action, client), now)
            if network.count >= CLIENT_ATTEMPTS:
                raise ApiError(
                    429, "rate_limited", "Try again later.", retry_after=ceil(network.expires - now),
                )
            network.count += 1
            identity = self._window(self._accounts, (action, account), now)
            identity.count += 1
            paced = identity.count > ACCOUNT_ATTEMPTS
        if paced:
            sleep(ACCOUNT_DELAY)
