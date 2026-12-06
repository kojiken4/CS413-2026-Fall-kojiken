"""Run studio browser tests against a fresh loopback app and database."""

import json
import os
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

from studio_storage.api_http import create_api_app
from studio_storage.studio import create_app


class StudioBrowserTestCase(TestCase):
    @classmethod
    def setUpClass(cls):
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        cls.browser = playwright.chromium.launch(channel=os.environ.get("ASSIGN09_BROWSER_CHANNEL"))
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.database_path = Path(directory) / "browser.sqlite3"
        self.credentials = {"username": "BrowserUser", "password": token_urlsafe(24)}
        self.registered = False
        # Bind first so the configured origin uses the port assigned by the OS.
        server = make_server("127.0.0.1", 0, create_api_app(), threaded=True)
        self.addCleanup(server.server_close)
        self.url = f"http://127.0.0.1:{server.server_port}"
        server.app = self.make_app()
        worker = Thread(target=server.serve_forever, name="studio-test-server", daemon=True)
        worker.start()
        self.addCleanup(worker.join, 5)
        self.addCleanup(server.shutdown)
        self.errors = []
        self.addCleanup(self.assertEqual, self.errors, [])

    def make_app(self):
        return create_app(database_path=self.database_path, origin=self.url)

    def page_in_new_context(self):
        context = self.browser.new_context()
        self.addCleanup(context.close)
        page = context.new_page()
        page.on("pageerror", lambda error: self.errors.append(str(error)))
        return page

    def csrf_headers(self, page):
        origin = {"Origin": self.url}
        bootstrap = page.request.get(f"{self.url}/api/v1/auth/csrf", headers=origin)
        self.assertEqual(bootstrap.status, 200)
        return origin | {"X-CSRF-Token": bootstrap.json()["csrf_token"]}

    def authenticated_page(self):
        page = self.page_in_new_context()
        headers = self.csrf_headers(page)
        if not self.registered:
            register = page.request.post(
                f"{self.url}/api/v1/auth/register", data=self.credentials, headers=headers,
            )
            self.assertEqual(register.status, 202)
            self.registered = True
        login = page.request.post(
            f"{self.url}/api/v1/auth/login", data=self.credentials, headers=headers,
        )
        self.assertEqual(login.status, 200)
        token = json.dumps(login.json()["csrf_token"])
        # Supply CSRF only for browser regression fixtures until the auth adapter
        # is implemented. Real requests still go through the protected app.
        page.context.add_init_script(rf"""(() => {{
            const fetch = window.fetch.bind(window);
            window.fetch = (path, options) => {{
                const library = typeof path === "string" &&
                    /^\/api\/v1\/(programs|collections)(\/|\?|$)/.test(path);
                if (!library || !["POST", "PUT", "DELETE"].includes(options?.method)) {{
                    return fetch(path, options);
                }}
                return fetch(path, {{
                    ...options, headers: {{ ...options.headers, "X-CSRF-Token": {token} }},
                }});
            }};
        }})();""")
        return page
