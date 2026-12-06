"""Account operations and session authorization, independent of HTTP."""

from collections.abc import Callable
from threading import Lock
from time import monotonic

from .auth_state import AttemptLimiter, IssuedToken, Proof, SessionState, authentication_required
from .errors import ApiError
from .passwords import Passwords, check_new_password, checked_username, invalid_credentials, normalized_password
from .sqlite_store import SQLiteDatabase


class Authentication:
    def __init__(self, database: SQLiteDatabase, *, clock: Callable[[], float] = monotonic) -> None:
        self._database = database
        self._passwords = Passwords()
        self._limit = AttemptLimiter(clock)
        self._sessions = SessionState(clock)
        # Serialize verifier updates with session issuance and revocation. Argon2
        # runs outside this lock; the verifier and context are checked again inside.
        self._lock = Lock()

    def bootstrap(self, proof: Proof) -> IssuedToken:
        with self._lock:
            return self._sessions.bootstrap(proof)

    def require_csrf(self, proof: Proof, *, authenticated: bool = False) -> None:
        with self._lock:
            self._sessions.require_csrf(proof, authenticated=authenticated)

    def require_account(self, session_cookie: str | None) -> str:
        with self._lock:
            return self._sessions.require_account(session_cookie)

    def public_account(self, account_id: str) -> dict[str, str]:
        account = self._database.find_account_by_id(account_id)
        if account is None:
            raise authentication_required()
        return {"id": account.id, "username": account.username}

    def _username_for_attempt(self, action: str, client: str, value: object) -> str:
        try:
            username = checked_username(value)
        except ApiError:
            self._limit.check(action, client, "")
            raise
        self._limit.check(action, client, username.lower())
        return username

    def register(self, client: str, username_value: object, password_value: object) -> None:
        username = self._username_for_attempt("register", client, username_value)
        password = normalized_password(password_value)
        check_new_password(password, username)
        self._database.create_account(username, self._passwords.hash(password))

    def login(self, proof: Proof, client: str, username_value: object, password_value: object) -> IssuedToken:
        username = self._username_for_attempt("login", client, username_value)
        password = normalized_password(password_value)
        observed = self._database.find_account_by_username(username)
        self._passwords.verify(observed.password_verifier if observed is not None else None, password)
        if observed is None:
            raise invalid_credentials()

        replacement = None
        if self._passwords.needs_rehash(observed.password_verifier):
            replacement = self._passwords.hash(password)
        with self._lock:
            self._sessions.require_csrf(proof)
            current = self._database.find_account_by_id(observed.id)
            if current is None or current.password_verifier != observed.password_verifier:
                raise invalid_credentials()
            if replacement is not None and not self._database.replace_password_verifier(
                observed.id, observed.password_verifier, replacement,
            ):
                raise invalid_credentials()
            return self._sessions.issue(observed.id, proof)

    def logout(self, proof: Proof) -> None:
        with self._lock:
            self._sessions.require_csrf(proof, authenticated=True)
            self._sessions.revoke(proof)

    def change_password(
        self, proof: Proof, client: str, account_id: str, current_value: object, new_value: object,
    ) -> IssuedToken:
        self._limit.check("password", client, account_id)
        current = normalized_password(current_value)
        new = normalized_password(new_value)
        account = self._database.find_account_by_id(account_id)
        if account is None:
            raise authentication_required()
        self._passwords.verify(account.password_verifier, current)
        check_new_password(new, account.username)
        replacement = self._passwords.hash(new)
        with self._lock:
            self._sessions.require_csrf(proof, authenticated=True)
            if self._sessions.require_account(proof.session) != account_id:
                raise authentication_required()
            if not self._database.replace_password_verifier(account_id, account.password_verifier, replacement):
                raise invalid_credentials()
            return self._sessions.issue(account_id, proof, revoke_other=True)
