"""Exercise authentication over HTTP with real SQLite and Argon2id."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from secrets import token_urlsafe
from sqlite3 import OperationalError
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from unittest import TestCase
from unittest.mock import patch

from argon2 import PasswordHasher, Type, extract_parameters

from studio_storage.api_http import create_api_app
from studio_storage.auth import Authentication
from studio_storage.auth_http import AuthHTTP
from studio_storage.auth_state import CSRF_SECONDS, IDLE_SECONDS, SESSION_SECONDS
from studio_storage.sqlite_store import SQLiteDatabase

ORIGIN = "http://127.0.0.1:8001"
SESSION = "lambda_session"
CONTEXT = "lambda_csrf_context"
AUTH_PATH = "/api/v1/auth"


class AuthApiTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "auth.sqlite3"
        self.database = SQLiteDatabase(self.path)
        self.now = 10.0
        self.app, self.authentication = self.make_app(self.database)
        self.client = self.app.test_client()
        self.password = token_urlsafe(24)
        self.new_password = token_urlsafe(24)

    def make_app(self, database, origin=ORIGIN):
        app = create_api_app()
        authentication = Authentication(database, clock=lambda: self.now)
        app.register_blueprint(AuthHTTP(authentication, origin).routes)
        return app, authentication

    def request(self, route, method="GET", *, token=None, client=None, origin=ORIGIN,
                source=ORIGIN, address="127.0.0.1", headers=None, **options):
        if client is None:
            client = self.client
        headers = dict(headers or {})
        if source is not None:
            headers["Origin"] = source
        if token is not None:
            headers["X-CSRF-Token"] = token
        return client.open(
            AUTH_PATH + route, method=method, base_url=origin, headers=headers,
            environ_overrides={"REMOTE_ADDR": address}, **options,
        )

    def bootstrap(self, client=None):
        response = self.request("/csrf", client=client)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        token = response.json["csrf_token"]
        self.assertRegex(token, r"^[A-Za-z0-9_-]{43}$")
        return token

    def register(self, username="Alice", password=None, *, token=None, client=None):
        token = token if token is not None else self.bootstrap(client)
        return self.request("/register", "POST", token=token, client=client,
                            json={"username": username, "password": password if password is not None else self.password})

    def login(self, username="Alice", password=None, *, token=None, client=None, **options):
        token = token if token is not None else self.bootstrap(client)
        return self.request("/login", "POST", token=token, client=client, **options,
                            json={"username": username, "password": password if password is not None else self.password})

    def change(self, token, *, client=None, current=None):
        return self.request("/password", "PUT", token=token, client=client, json={
            "current_password": self.password if current is None else current,
            "new_password": self.new_password,
        })

    def assert_error(self, response, status, code):
        self.assertEqual(response.status_code, status, response.get_data(as_text=True))
        self.assertEqual(response.json["error"]["code"], code)
        self.assertEqual(set(response.json["error"]), {"code", "message"})

    def copy_cookie(self, source, destination, name):
        cookie = source.get_cookie(name, domain="127.0.0.1")
        self.assertIsNotNone(cookie)
        destination.set_cookie(name, cookie.value, domain="127.0.0.1")
        return cookie.value

    def test_username_validation_and_duplicate_registration_have_generic_acknowledgement(self):
        with patch("studio_storage.auth_state.sleep"):
            for username in ("ab", "_alice", "álïce", "a b", "a" * 33):
                with self.subTest(username=username):
                    self.assert_error(self.register(username), 400, "invalid_request")
        original = self.register(" Alice_42 ")
        duplicate = self.register("aLIce_42", self.new_password)
        self.assertEqual(original.status_code, 202)
        self.assertEqual((duplicate.status_code, duplicate.json), (202, original.json))
        self.assertIsNone(original.headers.get("Set-Cookie"))
        account = self.database.find_account_by_username("ALICE_42")
        self.assertEqual(account.username, "Alice_42")
        self.assertEqual(self.login("alice_42").status_code, 200)
        self.assert_error(self.login("alice_42", self.new_password), 401, "invalid_credentials")

    def test_password_lengths_blocklist_unicode_normalization_and_no_truncation(self):
        with patch("studio_storage.auth_state.sleep"):
            for password in ("x" * 14, "x" * 257, "PasswordPassword", "LAMBDA-studio12345", "Alice Alice Alice"):
                with self.subTest(length=len(password)):
                    self.assert_error(self.register(password=password), 400, "password_policy")
        composed = "é" + " " + token_urlsafe(50)
        decomposed = "e\u0301" + composed[1:]
        self.assertEqual(self.register(password=decomposed).status_code, 202)
        self.assertEqual(self.login(password=composed).status_code, 200)
        long_password = self.password.ljust(255, "雪") + "α"
        self.assertEqual(self.register("Long", long_password).status_code, 202)
        self.assertEqual(self.login("Long", long_password).status_code, 200)
        self.assert_error(self.login("Long", long_password[:-1] + "β"), 401, "invalid_credentials")
        self.assertEqual(self.register("Minimum", self.password[:15]).status_code, 202)
        self.assert_error(self.register("Unicode", "\ud800" + self.password), 400, "invalid_request")

    def test_generic_credentials_malformed_verifier_and_supported_rehash(self):
        self.assertEqual(self.register().status_code, 202)
        wrong = self.login(password=self.new_password)
        unknown = self.login("Unknown", self.new_password)
        for response in (wrong, unknown):
            self.assert_error(response, 401, "invalid_credentials")
            self.assertIsNone(response.headers.get("Set-Cookie"))
        self.assertEqual(wrong.json, unknown.json)
        malformed = self.database.create_account("Malformed", "verifier-fixture-malformed")
        self.assertIsNotNone(malformed)
        with patch("studio_storage.auth_state.sleep"):
            corrupt = self.login("Malformed")
        self.assertEqual((corrupt.status_code, corrupt.json), (401, wrong.json))
        older = PasswordHasher(memory_cost=8192, time_cost=1, parallelism=1, type=Type.ID)
        old = older.hash(self.password)
        self.database.create_account("Corrupt", old + "\x00junk")
        self.assertEqual(self.login("Corrupt").json, wrong.json)
        self.database.create_account("Legacy", old)
        self.assertEqual(self.login("Legacy").status_code, 200)
        upgraded = self.database.find_account_by_username("Legacy").password_verifier
        self.assertNotEqual(upgraded, old)
        params = extract_parameters(upgraded)
        self.assertEqual((params.type, params.memory_cost, params.time_cost, params.parallelism),
                         (Type.ID, 19 * 1024, 2, 1))

    def test_session_rotation_logout_and_public_account_fields(self):
        anonymous = self.bootstrap()
        stolen_context = self.app.test_client()
        self.copy_cookie(self.client, stolen_context, CONTEXT)
        self.register(token=anonymous)
        login = self.login(token=anonymous)
        self.assertEqual(login.status_code, 200)
        session_token = login.json["csrf_token"]
        self.assertNotEqual(session_token, anonymous)
        self.assert_error(self.login(token=anonymous, client=stolen_context), 403, "csrf_failed")

        stale = self.app.test_client()
        old_cookie = self.copy_cookie(self.client, stale, SESSION)
        stored = self.authentication._sessions._sessions
        self.assertEqual(len(stored), 1)
        self.assertTrue(all(isinstance(key, bytes) and len(key) == 32 for key in stored))
        self.assertNotIn(old_cookie, stored)
        me = self.request("/me")
        self.assertEqual(me.json, {"id": self.database.find_account_by_username("Alice").id, "username": "Alice"})
        rotated = self.login(token=session_token)
        self.assertEqual(rotated.status_code, 200)
        self.assertNotEqual(self.client.get_cookie(SESSION, domain="127.0.0.1").value, old_cookie)
        self.assert_error(self.request("/me", client=stale), 401, "authentication_required")
        self.assert_error(self.request("/logout", "POST", token=session_token), 403, "csrf_failed")

        self.copy_cookie(self.client, stale, SESSION)
        sign_out = self.request("/logout", "POST", token=rotated.json["csrf_token"])
        self.assertEqual(sign_out.status_code, 204)
        self.assertIn("Max-Age=0", sign_out.headers["Set-Cookie"])
        self.assert_error(self.request("/me", client=stale), 401, "authentication_required")

    def test_password_change_revokes_all_old_sessions_and_keeps_one_new_session(self):
        self.register()
        first = self.login()
        second = self.app.test_client()
        self.assertEqual(self.login(client=second).status_code, 200)
        replay = self.app.test_client()
        self.copy_cookie(self.client, replay, SESSION)
        token = first.json["csrf_token"]
        self.assert_error(self.change(token, current=self.new_password), 401, "invalid_credentials")
        changed = self.change(token)
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(self.request("/me").status_code, 200)
        for client in (second, replay):
            self.assert_error(self.request("/me", client=client), 401, "authentication_required")
        self.assert_error(self.request("/logout", "POST", token=token), 403, "csrf_failed")
        self.assert_error(self.login(), 401, "invalid_credentials")
        self.assertEqual(self.login(password=self.new_password).status_code, 200)

    def test_session_idle_absolute_restart_and_malformed_cookie(self):
        self.assert_error(self.request("/me"), 401, "authentication_required")
        self.client.set_cookie(SESSION, "malformed", domain="127.0.0.1")
        self.assert_error(self.request("/me"), 401, "authentication_required")
        self.register()
        self.login()
        self.now += IDLE_SECONDS
        self.assert_error(self.request("/me"), 401, "authentication_required")
        self.assertEqual(self.login().status_code, 200)
        issued = self.now
        for elapsed in range(IDLE_SECONDS - 1, SESSION_SECONDS, IDLE_SECONDS - 1):
            self.now = issued + elapsed
            self.assertEqual(self.request("/me").status_code, 200)
        self.now = issued + SESSION_SECONDS
        self.assert_error(self.request("/me"), 401, "authentication_required")

        self.assertEqual(self.login().status_code, 200)
        reopened, _ = self.make_app(SQLiteDatabase(self.path))
        restarted = reopened.test_client()
        self.copy_cookie(self.client, restarted, SESSION)
        self.assert_error(self.request("/me", client=restarted), 401, "authentication_required")
        self.assertEqual(self.login(client=restarted).status_code, 200)

    def test_origin_and_csrf_checks_on_all_mutations(self):
        self.assert_error(self.request("/csrf", source=None), 403, "csrf_failed")
        self.assert_error(self.request("/csrf", source=ORIGIN + ".evil"), 403, "csrf_failed")
        self.assert_error(self.request("/csrf", headers={"Sec-Fetch-Site": "cross-site"}), 403, "csrf_failed")
        accepted = self.request("/csrf", source=None, headers={"Referer": ORIGIN + "/signin"})
        self.assertEqual(accepted.status_code, 200)
        anon = accepted.json["csrf_token"]
        payload = {"username": "Alice", "password": self.password}
        for route in ("/register", "/login"):
            for source, token in ((None, anon), ("null", anon), (ORIGIN, "invalid"), (ORIGIN, None)):
                with self.subTest(route=route, source=source, token_present=token is not None):
                    self.assert_error(self.request(route, "POST", token=token, source=source, json=payload),
                                      403, "csrf_failed")
        self.assertIsNone(self.database.find_account_by_username("Alice"))
        self.register(token=anon)
        session = self.login(token=anon).json["csrf_token"]
        for route, method, options in (
            ("/logout", "POST", {}),
            ("/password", "PUT", {"json": {"current_password": self.password, "new_password": self.new_password}}),
        ):
            for source, token in ((None, session), (ORIGIN + "/", session), (ORIGIN, anon)):
                with self.subTest(route=route, source=source):
                    self.assert_error(self.request(route, method, source=source, token=token, **options),
                                      403, "csrf_failed")
            self.assert_error(self.request(route, method, client=self.app.test_client(), **options),
                              401, "authentication_required")
        self.assertEqual(self.request("/me", source=None).status_code, 200)
        self.now += CSRF_SECONDS
        self.assert_error(self.request("/logout", "POST", token=session), 403, "csrf_failed")
        self.assertNotEqual(self.bootstrap(), session)

    def test_cookie_flags_in_loopback_and_https_and_loopback_transport_only(self):
        http = self.request("/csrf")
        cookie = http.headers["Set-Cookie"]
        self.assertTrue(cookie.startswith(CONTEXT + "="))
        self.assertIn("HttpOnly", cookie)
        self.assertIn("Path=/", cookie)
        self.assertIn("SameSite=Lax", cookie)
        self.assertNotIn("Secure", cookie)
        self.assertNotIn("Domain=", cookie)
        self.assert_error(self.request("/csrf", address="192.0.2.1"), 403, "csrf_failed")
        with self.assertRaises(ValueError):
            AuthHTTP(self.authentication, "http://192.0.2.1")
        origin = "https://studio.example"
        app, _ = self.make_app(self.database, origin)
        client = app.test_client()
        self.assert_error(self.request("/csrf", client=client, origin="http://studio.example", source=origin),
                          403, "csrf_failed")
        bootstrap = self.request("/csrf", client=client, origin=origin, source=origin)
        self.assertIn("__Host-" + CONTEXT + "=", bootstrap.headers["Set-Cookie"])
        token = bootstrap.json["csrf_token"]
        credentials = {"username": "Alice", "password": self.password}
        self.assertEqual(self.request("/register", "POST", client=client, origin=origin,
                                      source=origin, token=token, json=credentials).status_code, 202)
        login = self.request("/login", "POST", client=client, origin=origin,
                             source=origin, token=token, json=credentials)
        self.assertEqual(login.status_code, 200)
        cookie = login.headers["Set-Cookie"]
        for flag in ("__Host-" + SESSION + "=", "Secure", "HttpOnly", "Path=/", "SameSite=Lax"):
            self.assertIn(flag, cookie)
        self.assertNotIn("Domain=", cookie)

    def test_client_limit_recovers_and_account_pacing_does_not_lock_out_other_clients(self):
        self.register()
        anonymous = self.bootstrap()
        with patch("studio_storage.auth_state.sleep") as delay:
            for _ in range(30):
                response = self.login(username="aLiCe", password=self.new_password, token=anonymous,
                                      address="127.0.0.2")
                self.assert_error(response, 401, "invalid_credentials")
            limited = self.login(token=anonymous, address="127.0.0.2",
                                 headers={"X-Forwarded-For": "127.0.0.7"})
            self.assert_error(limited, 429, "rate_limited")
            self.assertEqual(limited.headers["Retry-After"], "60")
            self.assertGreater(delay.call_count, 0)
            delay.assert_called_with(0.25)
            other = self.app.test_client()
            self.assertEqual(self.login(client=other, address="127.0.0.3").status_code, 200)
        self.now += 60
        self.assertEqual(self.login(token=anonymous, address="127.0.0.2").status_code, 200)

    def test_registration_and_password_change_are_rate_limited_independently(self):
        token = self.bootstrap()
        with patch("studio_storage.auth_state.CLIENT_ATTEMPTS", 1):
            self.assertEqual(self.register(token=token).status_code, 202)
            self.assert_error(self.register("Different", token=token), 429, "rate_limited")
            login = self.login(token=token)
            self.assertEqual(login.status_code, 200)
            session_token = login.json["csrf_token"]
            self.assert_error(self.change(session_token, current=self.new_password), 401, "invalid_credentials")
            self.assert_error(self.change(session_token), 429, "rate_limited")
            self.now += 60
            self.assertEqual(self.change(session_token).status_code, 200)

    def test_password_change_blocks_a_login_that_verified_the_old_password(self):
        self.register()
        token = self.login().json["csrf_token"]
        second = self.app.test_client()
        anonymous = self.bootstrap(second)
        verified = Event()
        resume = Event()
        verify = self.authentication._passwords.verify
        login_thread = None

        def pause_old_login(verifier, password):
            verify(verifier, password)
            if get_ident() == login_thread:
                verified.set()
                if not resume.wait(8):
                    raise RuntimeError("test login did not resume")

        def delayed_login():
            nonlocal login_thread
            login_thread = get_ident()
            return self.login(token=anonymous, client=second)

        with patch.object(self.authentication._passwords, "verify", side_effect=pause_old_login):
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(delayed_login)
                try:
                    self.assertTrue(verified.wait(8))
                    self.assertEqual(self.change(token).status_code, 200)
                finally:
                    resume.set()
                result = pending.result(timeout=8)
        self.assert_error(result, 401, "invalid_credentials")
        self.assertIsNone(result.headers.get("Set-Cookie"))

    def test_storage_failure_uses_a_redacted_json_error_and_never_issues_a_cookie(self):
        self.register()
        token = self.bootstrap()
        account = self.database.find_account_by_username("Alice")
        private = f"{self.password} {token} {account.password_verifier}"
        with self.assertLogs(self.app.logger, "ERROR") as captured:
            with patch.object(self.database, "find_account_by_username", side_effect=OperationalError(private)):
                result = self.login(token=token)
        self.assert_error(result, 500, "internal_error")
        text = result.get_data(as_text=True) + "\n".join(captured.output)
        for secret in private.split(" "):
            self.assertNotIn(secret, text)
        self.assertIsNone(result.headers.get("Set-Cookie"))

        self.assertEqual(self.login(token=token).status_code, 200)
        raw_cookie = self.client.get_cookie(SESSION, domain="127.0.0.1").value
        with self.assertLogs(self.app.logger, "ERROR") as captured:
            with patch.object(self.database, "find_account_by_id", side_effect=OperationalError(raw_cookie)):
                result = self.request("/me")
        self.assert_error(result, 500, "internal_error")
        self.assertNotIn(raw_cookie, result.get_data(as_text=True) + "\n".join(captured.output))
