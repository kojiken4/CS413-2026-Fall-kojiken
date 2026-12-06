"""Bind the authentication service to HTTP, same-origin requests and cookies."""

from ipaddress import ip_address
from urllib.parse import urlsplit

from flask import Blueprint, Response, jsonify, request

from .api_http import read_json
from .auth import Authentication
from .auth_state import CSRF_SECONDS, SESSION_SECONDS, IssuedToken, Proof, csrf_failed
from .errors import invalid_request

REGISTRATION_ACK = "If registration was accepted, you can now sign in."


def _fields(*names: str) -> tuple[object, ...]:
    body = read_json()
    if not isinstance(body, dict) or body.keys() != set(names):
        raise invalid_request("Send the required authentication fields only.")
    return tuple(body[name] for name in names)


class AuthHTTP:
    def __init__(self, authentication: Authentication, origin: str) -> None:
        target = urlsplit(origin)
        if (
            target.scheme not in {"http", "https"} or target.hostname is None
            or target.netloc != target.netloc.lower() or target.username is not None
            or origin != f"{target.scheme}://{target.netloc}"
            or target.port == (443 if target.scheme == "https" else 80)
        ):
            raise ValueError("Configure a single origin with scheme, hostname and optional non-default port.")
        if target.scheme == "http" and target.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("HTTP authentication is supported only on loopback.")
        self._authentication = authentication
        self._origin = origin
        self._secure = target.scheme == "https"
        prefix = "__Host-" if self._secure else ""
        self.session_cookie = prefix + "lambda_session"
        self.context_cookie = prefix + "lambda_csrf_context"
        self.routes = Blueprint("auth", __name__, url_prefix="/api/v1/auth")
        self.routes.add_url_rule("/csrf", view_func=self.bootstrap)
        self.routes.add_url_rule("/register", view_func=self.register, methods=["POST"])
        self.routes.add_url_rule("/login", view_func=self.login, methods=["POST"])
        self.routes.add_url_rule("/logout", view_func=self.logout, methods=["POST"])
        self.routes.add_url_rule("/me", view_func=self.me)
        self.routes.add_url_rule("/password", view_func=self.password, methods=["PUT"])

    def _require_transport(self) -> None:
        if request.is_secure != self._secure:
            raise csrf_failed()
        if not self._secure:
            try:
                loopback = ip_address(request.remote_addr or "").is_loopback
            except ValueError:
                loopback = False
            if not loopback:
                raise csrf_failed()

    def _proof(self) -> Proof:
        return Proof(
            request.cookies.get(self.session_cookie),
            request.cookies.get(self.context_cookie),
            request.headers.get("X-CSRF-Token"),
        )

    def _require_origin(self, *, bootstrap: bool = False) -> None:
        header = request.headers.get("Origin")
        if not bootstrap:
            if header != self._origin:
                raise csrf_failed()
            return
        if header is not None and header != self._origin:
            raise csrf_failed()
        site = request.headers.get("Sec-Fetch-Site")
        if site is not None and site != "same-origin":
            raise csrf_failed()
        referer = request.headers.get("Referer")
        if referer is not None:
            try:
                url = urlsplit(referer)
            except ValueError:
                raise csrf_failed() from None
            if f"{url.scheme}://{url.netloc}" != self._origin:
                raise csrf_failed()
        if header is None and referer is None and site is None:
            raise csrf_failed()

    def _set_cookie(self, response: Response, name: str, value: str, max_age: int) -> None:
        response.set_cookie(
            name, value, max_age=max_age, httponly=True, samesite="Lax", secure=self._secure, path="/",
        )

    def _issued_response(self, issued: IssuedToken) -> Response:
        response = jsonify(csrf_token=issued.csrf_token)
        response.headers["Cache-Control"] = "no-store"
        if issued.context is not None:
            self._set_cookie(response, self.context_cookie, issued.context, CSRF_SECONDS)
        if issued.session is not None:
            self._set_cookie(response, self.session_cookie, issued.session, SESSION_SECONDS)
            self._set_cookie(response, self.context_cookie, "", 0)
        return response

    def _check_preauth(self, proof: Proof) -> None:
        self._require_transport()
        self._require_origin()
        self._authentication.require_csrf(proof)

    def require_account(self, *, mutation: bool = False) -> str:
        """Resolve the authenticated owner for a protected request."""
        self._require_transport()
        proof = self._proof()
        account_id = self._authentication.require_account(proof.session)
        if mutation:
            self._require_origin()
            self._authentication.require_csrf(proof, authenticated=True)
        return account_id

    def bootstrap(self) -> Response:
        self._require_transport()
        self._require_origin(bootstrap=True)
        return self._issued_response(self._authentication.bootstrap(self._proof()))

    def register(self) -> Response:
        self._check_preauth(self._proof())
        username, password = _fields("username", "password")
        self._authentication.register(request.remote_addr or "", username, password)
        response = jsonify(message=REGISTRATION_ACK)
        response.status_code = 202
        return response

    def login(self) -> Response:
        proof = self._proof()
        self._check_preauth(proof)
        username, password = _fields("username", "password")
        return self._issued_response(
            self._authentication.login(proof, request.remote_addr or "", username, password),
        )

    def logout(self) -> Response:
        self.require_account(mutation=True)
        self._authentication.logout(self._proof())
        response = Response(status=204)
        self._set_cookie(response, self.session_cookie, "", 0)
        self._set_cookie(response, self.context_cookie, "", 0)
        return response

    def me(self) -> Response:
        response = jsonify(self._authentication.public_account(self.require_account()))
        response.headers["Cache-Control"] = "no-store"
        return response

    def password(self) -> Response:
        account_id = self.require_account(mutation=True)
        current, new = _fields("current_password", "new_password")
        return self._issued_response(self._authentication.change_password(
            self._proof(), request.remote_addr or "", account_id, current, new,
        ))
