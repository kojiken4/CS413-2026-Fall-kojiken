"""Check the actual browser headers and session cookie on an isolated auth app."""

from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from threading import Thread

from werkzeug.serving import make_server

from browser_support import StudioBrowserTestCase
from studio_storage.api_http import create_api_app
from studio_storage.auth import Authentication
from studio_storage.auth_http import AuthHTTP
from studio_storage.sqlite_store import SQLiteDatabase


class AuthBootstrapBrowserTests(StudioBrowserTestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        database = SQLiteDatabase(Path(directory) / "browser-auth.sqlite3")
        app = create_api_app()
        app.add_url_rule("/", view_func=lambda: "<title>Authentication transport test</title>")
        server = make_server("127.0.0.1", 0, app, threaded=True)
        self.addCleanup(server.server_close)
        self.url = f"http://127.0.0.1:{server.server_port}"
        app.register_blueprint(AuthHTTP(Authentication(database), self.url).routes)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)
        self.errors = []
        self.addCleanup(self.assertEqual, self.errors, [])

    def test_browser_bootstraps_without_explicit_origin_and_uses_http_only_session(self):
        page = self.page_in_new_context()
        page.goto(self.url)
        with page.expect_request("**/api/v1/auth/csrf") as sent:
            result = page.evaluate("""async password => {
                const bootstrap = await fetch("/api/v1/auth/csrf");
                if (!bootstrap.ok) return { status: bootstrap.status };
                const { csrf_token } = await bootstrap.json();
                const options = {
                    method: "POST",
                    headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf_token },
                    body: JSON.stringify({ username: "Browser", password }),
                };
                const register = await fetch("/api/v1/auth/register", options);
                const login = await fetch("/api/v1/auth/login", options);
                const account = await fetch("/api/v1/auth/me");
                return {
                    status: bootstrap.status, register: register.status, login: login.status,
                    account: account.status, username: (await account.json()).username,
                    cookie: document.cookie,
                };
            }""", token_urlsafe(24))
        headers = sent.value.all_headers()
        self.assertNotIn("origin", headers)
        self.assertEqual(headers.get("sec-fetch-site"), "same-origin")
        self.assertEqual(result, {
            "status": 200, "register": 202, "login": 200, "account": 200,
            "username": "Browser", "cookie": "",
        })
        cookie = next(cookie for cookie in page.context.cookies() if cookie["name"] == "lambda_session")
        self.assertTrue(cookie["httpOnly"])
