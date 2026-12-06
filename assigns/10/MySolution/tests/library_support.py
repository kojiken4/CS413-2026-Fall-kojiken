"""Register isolated accounts and sign in through the real authentication API."""

from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from unittest import TestCase

from studio_storage import http

ORIGIN = "http://localhost"
AUTH = "/api/v1/auth"
SESSION = "lambda_session"


class LibraryApiTestCase(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.database_path = Path(directory) / "library.sqlite3"
        self.app = http.create_app(database_path=self.database_path, origin=ORIGIN)
        self.username = "LibraryUser"
        self.password = token_urlsafe(24)
        self.client = self.signed_in_client(register=True)

    def start_session(self, *, app=None, username=None, password=None, register=False):
        app = self.app if app is None else app
        client = app.test_client()
        origin_headers = {"Origin": ORIGIN}
        response = client.get(f"{AUTH}/csrf", headers=origin_headers)
        self.assertEqual(response.status_code, 200)
        headers = origin_headers | {"X-CSRF-Token": response.json["csrf_token"]}
        credentials = {"username": username or self.username, "password": password or self.password}
        if register:
            registered = client.post(f"{AUTH}/register", json=credentials, headers=headers)
            self.assertEqual(registered.status_code, 202)
        signed_in = client.post(f"{AUTH}/login", json=credentials, headers=headers)
        self.assertEqual(signed_in.status_code, 200)
        return client, signed_in.json["csrf_token"]

    def signed_in_client(self, *, app=None, register=False):
        client, token = self.start_session(app=app, register=register)
        # Preserve ordinary client.get/put calls in the authenticated regression
        # suite. Security tests can use raw clients to omit or vary either header.
        client.environ_base.update(HTTP_ORIGIN=ORIGIN, HTTP_X_CSRF_TOKEN=token)
        return client
