"""Verify the recovery CLI and kill a real library writer around COMMIT."""

import os
import sqlite3
import subprocess
import sys
from contextlib import closing, contextmanager
from multiprocessing import get_context
from secrets import token_urlsafe
from threading import Event
from unittest.mock import patch

from library_support import AUTH, ORIGIN, SESSION, LibraryApiTestCase
from studio_storage.recovery import check_database
from studio_storage.sqlite_store import SQLiteDatabase
from studio_storage.studio import create_app

PROGRAMS = "/api/v1/programs"
COLLECTIONS = "/api/v1/collections"
APPENDED = {
    "name": "Appended",
    "source": "0" + " " * 16_383,
    "expected": {"kind": "value", "value": "0"},
}


def _pause_library_write(database_path, credentials, collection_path, boundary, signal):
    """Child process, using a test-only hook around the real transaction."""
    with signal:
        app = create_app(database_path=database_path, origin=ORIGIN)
        client = app.test_client()
        origin = {"Origin": ORIGIN}
        bootstrapped = client.get(f"{AUTH}/csrf", headers=origin).json["csrf_token"]
        login = client.post(
            f"{AUTH}/login", headers=origin | {"X-CSRF-Token": bootstrapped}, json=credentials,
        )
        if login.status_code != 200:
            signal.send(("login_failed", login.status_code))
            return
        csrf = login.json["csrf_token"]
        original = SQLiteDatabase.transaction

        def pause(status, pending):
            journal = database_path.with_name(database_path.name + "-journal")
            signal.send((status, pending, journal.exists()))
            # The parent kills this process before the wrapper can unwind.
            Event().wait(30)

        @contextmanager
        def transaction(database, *, write=False):
            with original(database, write=write) as connection:
                if write and boundary == "before_commit":
                    connection.execute("PRAGMA cache_size = 3")
                yield connection
                if write and boundary == "before_commit":
                    pause(boundary, connection.in_transaction)
            if write and boundary == "after_commit":
                pause(boundary, False)

        with patch.object(SQLiteDatabase, "transaction", transaction):
            response = client.post(
                f"{collection_path}/cases",
                json=APPENDED,
                headers=origin | {"X-CSRF-Token": csrf, "If-Match": '"2"'},
            )
        signal.send(("response_before_termination", response.status_code))


class RecoveryTests(LibraryApiTestCase):
    def recovery(self, *args):
        return subprocess.run(
            [sys.executable, "-B", "-m", "studio_storage.recovery", *map(str, args)],
            capture_output=True, text=True, timeout=20,
        )

    def assert_success(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)

    def make_backup_path(self, name):
        archives = self.database_path.parent / "archives"
        archives.mkdir(mode=0o700, exist_ok=True)
        return archives / name

    def create_collection(self):
        created = self.client.post(COLLECTIONS, json={"name": "Recovery checks"})
        self.assertEqual(created.status_code, 201)
        collection_id = created.json["collection"]["id"]
        target = f"{COLLECTIONS}/{collection_id}"
        initial = {"name": "Initial", "source": "6 * 7",
                   "expected": {"kind": "value", "value": "42"}}
        appended = self.client.post(f"{target}/cases", json=initial, headers={"If-Match": '"1"'})
        self.assertEqual(appended.status_code, 201)
        self.assertEqual(appended.headers["ETag"], '"2"')
        return target, appended.json["collection"]

    def test_clean_restart_keeps_accounts_and_records_but_expires_sessions(self):
        saved = self.client.post(PROGRAMS, json={"name": "Program", "source": "42"}).json["program"]
        collection_path, collection = self.create_collection()
        account = self.client.get(f"{AUTH}/me").json
        raw_cookie = self.client.get_cookie(SESSION).value
        self.client = None
        self.app = None

        reopened = create_app(database_path=self.database_path, origin=ORIGIN)
        expired = reopened.test_client()
        expired.set_cookie(SESSION, raw_cookie)
        self.assertEqual(expired.get(f"{AUTH}/me").status_code, 401)
        signed_in = self.signed_in_client(app=reopened)
        self.assertEqual(signed_in.get(f"{AUTH}/me").json, account)
        self.assertEqual(signed_in.get(f"{PROGRAMS}/{saved['id']}").json["program"], saved)
        self.assertEqual(signed_in.get(collection_path).json["collection"], collection)
        self.assert_success(self.recovery("check", self.database_path))

    def test_online_backup_restore_and_session_invalidation(self):
        response = self.client.post(PROGRAMS, json={"name": "Saved program", "source": "42"})
        self.assertEqual(response.status_code, 201)
        program = response.json["program"]
        target = f"{PROGRAMS}/{program['id']}"
        collection_path, collection = self.create_collection()
        old_cookie = self.client.get_cookie(SESSION).value
        old_csrf = self.client.environ_base["HTTP_X_CSRF_TOKEN"]
        account_id = self.client.get(f"{AUTH}/me").json["id"]
        env_value = token_urlsafe(32)
        self.database_path.with_name(".env").write_text(f"DEPLOYMENT_SECRET={env_value}\n", encoding="utf-8")
        backup = self.make_backup_path("snapshot.sqlite3")

        # Hold an uncommitted change while the independent backup command reads
        # from the live database. The snapshot must contain the last commit.
        with closing(sqlite3.connect(self.database_path, autocommit=True)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("UPDATE programs SET source = ? WHERE id = ?", ("later write", program["id"]))
            self.assert_success(self.recovery("backup", self.database_path, backup))
            writer.execute("COMMIT")

        self.assert_success(self.recovery("check", backup))
        snapshot_bytes = backup.read_bytes()
        for secret in (self.password, old_cookie, old_csrf, env_value):
            self.assertNotIn(secret.encode(), snapshot_bytes)
        if os.name == "posix":
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        with closing(sqlite3.connect(backup)) as snapshot:
            tables = snapshot.execute("SELECT name FROM sqlite_schema WHERE type = 'table'").fetchall()
            self.assertEqual({name for name, in tables}, {"accounts", "programs", "collections", "cases"})
            verifier = snapshot.execute("SELECT password_verifier FROM accounts WHERE id = ?", (account_id,)).fetchone()
            self.assertTrue(verifier[0].startswith("$argon2id$"))

        self.assertEqual(self.client.get(target).json["program"]["source"], "later write")
        self.assertEqual(self.recovery("restore", backup, self.database_path).returncode, 1)
        self.assertEqual(self.client.get(target).json["program"]["source"], "later write")

        # No server or SQLite connection remains open. Discard the app and its
        # in-memory sessions before replacing the live file.
        self.client = None
        self.app = None
        self.assert_success(self.recovery("restore", backup, self.database_path, "--offline"))
        self.assert_success(self.recovery("check", self.database_path))
        self.assertEqual(backup.read_bytes(), snapshot_bytes)
        reopened = create_app(database_path=self.database_path, origin=ORIGIN)
        pre_restore_session = reopened.test_client()
        pre_restore_session.set_cookie(SESSION, old_cookie)
        self.assertEqual(pre_restore_session.get(target).status_code, 401)
        signed_in = self.signed_in_client(app=reopened)
        self.assertEqual(signed_in.get(f"{AUTH}/me").json["id"], account_id)
        self.assertEqual(signed_in.get(target).json["program"], program)
        self.assertEqual(signed_in.get(collection_path).json["collection"], collection)

    def test_invalid_backups_and_sidecars_leave_live_file_untouched(self):
        created = self.client.post(PROGRAMS, json={"name": "Keep me", "source": "1"})
        self.assertEqual(created.status_code, 201)
        original = self.database_path.read_bytes()
        corrupt = self.make_backup_path("corrupt.sqlite3")
        corrupt.write_bytes(b"not SQLite")
        wrong_schema = self.make_backup_path("wrong-schema.sqlite3")
        with closing(sqlite3.connect(wrong_schema, autocommit=True)) as connection:
            connection.execute("PRAGMA user_version = 1")
            connection.execute("CREATE TABLE accounts (id TEXT)")
        invalid_owner = self.make_backup_path("invalid-owner.sqlite3")
        self.assert_success(self.recovery("backup", self.database_path, invalid_owner))
        with closing(sqlite3.connect(invalid_owner, autocommit=True)) as connection:
            connection.execute("PRAGMA foreign_keys = OFF")
            connection.execute("UPDATE programs SET owner_id = 'unknown'")
        for candidate in (corrupt, wrong_schema, invalid_owner):
            with self.subTest(candidate=candidate.name):
                self.assertEqual(self.recovery("check", candidate).returncode, 1)
                self.assertEqual(self.recovery("restore", candidate, self.database_path, "--offline").returncode, 1)
                self.assertEqual(self.database_path.read_bytes(), original)

        valid = self.make_backup_path("valid.sqlite3")
        self.assert_success(self.recovery("backup", self.database_path, valid))
        saved = valid.read_bytes()
        self.assertEqual(self.recovery("backup", self.database_path, valid).returncode, 1)
        self.assertEqual(valid.read_bytes(), saved)
        self.assertEqual(self.recovery("restore", self.database_path, self.database_path, "--offline").returncode, 1)
        for suffix in ("-journal", "-wal", "-shm"):
            with self.subTest(suffix=suffix):
                sidecar = self.database_path.with_name(self.database_path.name + suffix)
                sidecar.write_bytes(b"test sidecar")
                try:
                    rejected = self.recovery("restore", valid, self.database_path, "--offline")
                    self.assertEqual(rejected.returncode, 1)
                    self.assertIn("journal files", rejected.stderr)
                    self.assertEqual(sidecar.read_bytes(), b"test sidecar")
                    self.assertEqual(self.database_path.read_bytes(), original)
                finally:
                    sidecar.unlink()

    def kill_writer_at(self, collection_path, boundary):
        spawn = get_context("spawn")
        receive, send = spawn.Pipe(duplex=False)
        process = spawn.Process(target=_pause_library_write, args=(
            self.database_path, {"username": self.username, "password": self.password},
            collection_path, boundary, send,
        ))
        with receive, send:
            process.start()
            send.close()
            try:
                self.assertTrue(receive.poll(15), "writer did not reach the commit boundary")
                self.assertEqual(receive.recv(), (boundary, boundary == "before_commit", boundary == "before_commit"))
                self.assertTrue(process.is_alive())
            finally:
                if process.is_alive():
                    process.kill()
                process.join(8)
                exitcode = process.exitcode
                if exitcode is not None:
                    process.close()
            self.assertIsNotNone(exitcode)
            self.assertNotEqual(exitcode, 0)

    def test_process_killed_before_commit_recovers_complete_prior_state(self):
        collection_path, original = self.create_collection()
        self.kill_writer_at(collection_path, "before_commit")
        reopened = create_app(database_path=self.database_path, origin=ORIGIN)
        self.assert_success(self.recovery("check", self.database_path))
        account = self.signed_in_client(app=reopened)
        recovered = account.get(collection_path)
        self.assertEqual(recovered.headers["ETag"], '"2"')
        self.assertEqual(recovered.json["collection"], original)

    def test_process_killed_after_commit_recovers_complete_new_state(self):
        collection_path, original = self.create_collection()
        self.kill_writer_at(collection_path, "after_commit")
        reopened = create_app(database_path=self.database_path, origin=ORIGIN)
        check_database(self.database_path)
        account = self.signed_in_client(app=reopened)
        recovered = account.get(collection_path)
        self.assertEqual(recovered.headers["ETag"], '"3"')
        document = recovered.json["collection"]
        self.assertEqual(document["revision"], 3)
        self.assertEqual(document["cases"][0], original["cases"][0])
        self.assertEqual(len(document["cases"]), 2)
        self.assertEqual(
            {field: document["cases"][1][field] for field in APPENDED},
            APPENDED,
        )
