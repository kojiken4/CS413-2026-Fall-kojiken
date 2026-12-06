"""Exercise the durable library and accounts through real SQLite transactions."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from sqlite3 import IntegrityError, OperationalError, connect
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase
from unittest.mock import patch

from studio_storage.errors import ApiError
from studio_storage.models import CaseWrite, CollectionWrite, ErrorExpectation, ProgramWrite, ValueExpectation
from studio_storage.service import revision_tag
from studio_storage.sqlite_store import SQLiteDatabase


def program(name, source="6 * 7"):
    return ProgramWrite(name, source, "")


def case(name, source="6 * 7", expected=ValueExpectation("42")):
    return CaseWrite(name, source, expected, "")


class SQLiteStoreTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "studio.sqlite3"
        self.database = SQLiteDatabase(self.path)
        self.alice = self.database.create_account("Alice", "alice-verifier-fixture")
        self.bob = self.database.create_account("Bob", "bob-verifier-fixture")
        self.library = self.database.library(self.alice.id)

    def assert_api_error(self, status, code, operation, *args):
        with self.assertRaises(ApiError) as raised:
            operation(*args)
        error = raised.exception
        self.assertEqual((error.status, error.code), (status, code))
        return error

    def test_accounts_settings_and_data_survive_reopen(self):
        self.assertIsNone(self.database.create_account("aLiCe", "different-verifier-fixture"))
        self.assertEqual(self.database.find_account_by_username("ALICE"), self.alice)
        self.assertTrue(self.database.replace_password_verifier(
            self.alice.id, "alice-verifier-fixture", "updated-verifier-fixture",
        ))
        self.assertFalse(self.database.replace_password_verifier(
            self.alice.id, "alice-verifier-fixture", "stale-verifier-fixture",
        ))
        saved = self.library.create_program(program("Product", "\n6 * 7 "))
        collection = self.library.create_collection(CollectionWrite("Examples", ""))
        collection = self.library.append_case(collection.id, '"1"', case("Value"))
        collection = self.library.append_case(
            collection.id, '"2"', case("Type error", "1 + true", ErrorExpectation("type")),
        )
        db = SQLiteDatabase(self.path)
        account = db.find_account_by_id(self.alice.id)
        self.assertEqual((account.id, account.username, account.password_verifier), (
            self.alice.id, "Alice", "updated-verifier-fixture",
        ))
        reopened = db.library(account.id)
        self.assertEqual(reopened.get_program(saved.id), saved)
        self.assertEqual(reopened.get_collection(collection.id), collection)
        for _ in range(2):
            with db.transaction() as connection:
                for setting, sql, value in (
                    ("version", "PRAGMA user_version", 1),
                    ("foreign_keys", "PRAGMA foreign_keys", 1),
                    ("synchronous", "PRAGMA synchronous", 3),
                    ("journal", "PRAGMA journal_mode", "delete"),
                    ("integrity", "PRAGMA integrity_check", "ok"),
                ):
                    with self.subTest(setting=setting):
                        self.assertEqual(connection.execute(sql).fetchone()[0], value)
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_schema_setup_is_atomic_and_unknown_versions_are_rejected(self):
        uninitialized = self.path.with_name("incomplete.sqlite3")
        with closing(connect(uninitialized)) as connection:
            connection.execute("CREATE TABLE cases (id TEXT)")
            with self.assertRaises(OperationalError):
                SQLiteDatabase(uninitialized)
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 0)
            self.assertEqual(connection.execute(
                "SELECT name FROM sqlite_schema WHERE type = 'table'",
            ).fetchall(), [("cases",)])
        with self.database.transaction(write=True) as connection:
            connection.execute("PRAGMA user_version = 99")
        with self.assertRaisesRegex(RuntimeError, "Unsupported SQLite schema version"):
            SQLiteDatabase(self.path)

    def test_ownership_scopes_names_records_and_nested_cases(self):
        other = self.database.library(self.bob.id)
        saved = self.library.create_program(program("Example"))
        their_program = other.create_program(program("Example"))
        collection = self.library.create_collection(CollectionWrite("Example", ""))
        collection = self.library.append_case(collection.id, '"1"', case("Value"))
        theirs = other.create_collection(CollectionWrite("Example", ""))
        theirs = other.append_case(theirs.id, '"1"', case("Value"))
        case_id = collection.cases[0].id

        self.assertEqual(other.list_programs(None, None)[0], (their_program,))
        self.assertEqual(other.list_collections(None, None)[0], (theirs,))
        for operation, args in (
            (other.get_program, (saved.id,)),
            (other.update_program, (saved.id, '"99"', program("Changed"))),
            (other.delete_program, (saved.id, None)),
            (other.get_collection, (collection.id,)),
            (other.update_collection, (collection.id, 'bad', CollectionWrite("Changed", ""))),
            (other.delete_collection, (collection.id, None)),
            (other.append_case, (collection.id, None, case("Added"))),
            (other.update_case, (collection.id, case_id, None, case("Changed"))),
            (other.delete_case, (collection.id, case_id, None)),
            (other.delete_case, (theirs.id, case_id, None)),
        ):
            with self.subTest(operation=operation.__name__):
                error = self.assert_api_error(404, "record_not_found", operation, *args)
                self.assertIsNone(error.current_revision)

        self.assert_api_error(409, "duplicate_name", self.library.create_program, program("Example"))
        self.assert_api_error(
            409, "duplicate_name", self.library.create_collection, CollectionWrite("Example", ""),
        )
        self.assert_api_error(
            409, "duplicate_name", self.library.append_case, collection.id, '"2"', case("Value"),
        )
        self.assertEqual(self.library.get_program(saved.id), saved)
        self.assertEqual(self.library.get_collection(collection.id), collection)

    def test_foreign_key_rejects_a_case_with_the_wrong_collection_owner(self):
        collection = self.library.create_collection(CollectionWrite("My collection", ""))
        with self.assertRaises(IntegrityError), self.database.transaction(write=True) as connection:
            connection.execute(
                """INSERT INTO cases (owner_id, collection_id, id, position, name, source, description,
                                      expected_kind, expected_text) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (self.bob.id, collection.id, "case-id", 0, "Case", "6 * 7", "", "value", "42"),
            )
        self.assertEqual(self.library.get_collection(collection.id).cases, ())

    def test_capacity_counts_cases_per_account_and_cascade_frees_space(self):
        other = self.database.library(self.bob.id)
        collection = self.library.create_collection(CollectionWrite("Cases", ""))
        self.library.append_case(collection.id, '"1"', case("First"))
        self.library.create_program(program("Program"))
        with patch("studio_storage.service.MAX_RECORDS", 3):
            self.assert_api_error(409, "capacity_limit", self.library.create_program, program("Extra"))
            self.assert_api_error(409, "capacity_limit", self.library.append_case, collection.id, '"2"', case("Next"))
            other.create_program(program("Still has room"))
            self.library.delete_collection(collection.id, '"2"')
            self.library.create_program(program("Freed one"))
            self.library.create_program(program("Freed two"))
        with self.database.transaction() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM cases").fetchone()[0], 0)

    def test_case_failure_rolls_back_revision_and_all_case_rows(self):
        collection = self.library.create_collection(CollectionWrite("Atomic", ""))
        collection = self.library.append_case(collection.id, '"1"', case("First"))
        with self.database.transaction(write=True) as connection:
            connection.execute("""
                CREATE TRIGGER reject_case BEFORE INSERT ON cases
                WHEN NEW.name = 'Rejected'
                BEGIN SELECT RAISE(ABORT, 'test write failure'); END
            """)
        with self.assertRaises(IntegrityError):
            self.library.append_case(collection.id, '"2"', case("Rejected"))
        reopened = SQLiteDatabase(self.path).library(self.alice.id)
        self.assertEqual(reopened.get_collection(collection.id), collection)
        updated = reopened.append_case(collection.id, '"2"', case("Second"))
        updated = reopened.update_case(collection.id, updated.cases[0].id, '"3"', case("Revised"))
        self.assertEqual([entry.name for entry in updated.cases], ["Revised", "Second"])
        self.assertEqual(updated.cases[0].id, collection.cases[0].id)
        updated = reopened.delete_case(collection.id, updated.cases[0].id, '"4"')
        self.assertEqual(updated.revision, 5)
        self.assertEqual([entry.name for entry in updated.cases], ["Second"])

    def test_two_collection_mutations_with_one_etag_have_one_winner(self):
        collection = self.library.create_collection(CollectionWrite("Concurrent", ""))
        start = Barrier(2, timeout=10)
        operations = (
            (self.library.append_case, case("Concurrent case")),
            (self.library.update_collection, CollectionWrite("Changed", "")),
        )

        def mutate(operation, fields):
            start.wait()
            try:
                return operation(collection.id, '"1"', fields)
            except ApiError as error:
                return error

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(mutate, *operation) for operation in operations]
            results = [future.result(timeout=12) for future in futures]
        errors = [result for result in results if isinstance(result, ApiError)]
        self.assertEqual(len(errors), 1)
        self.assertEqual((errors[0].status, errors[0].code, errors[0].current_revision), (
            409, "revision_conflict", 2,
        ))
        self.assertIn(self.library.get_collection(collection.id), results)

    def test_account_cursor_captures_old_case_contents_and_expires(self):
        self.library.create_collection(CollectionWrite("First", ""))
        old = self.library.create_collection(CollectionWrite("Second", ""))
        old = self.library.append_case(old.id, '"1"', case("Original"))
        self.library.create_collection(CollectionWrite("Third", ""))
        with patch("studio_storage.pagination.monotonic", return_value=10) as time:
            _, token = self.library.list_collections(1, None)
            self.library.update_case(old.id, old.cases[0].id, revision_tag(old.revision), case("Revised"))
            self.library.create_collection(CollectionWrite("Fourth", ""))

            session = self.database.library(self.alice.id)
            items, next_token = session.list_collections(None, token)
            self.assertEqual(items, (old,))
            tail, end = session.list_collections(None, next_token)
            self.assertEqual([record.name for record in tail], ["Third"])
            self.assertIsNone(end)
            expected = self.assert_api_error(400, "invalid_request", session.list_collections, None, "unknown")
            other = self.database.library(self.bob.id)
            self.assertEqual(str(self.assert_api_error(
                400, "invalid_request", other.list_collections, None, token,
            )), str(expected))
            self.assert_api_error(400, "invalid_request", session.list_programs, None, token)
            self.assert_api_error(400, "invalid_request", session.list_collections, 2, token)
            reopened = SQLiteDatabase(self.path).library(self.alice.id)
            self.assert_api_error(400, "invalid_request", reopened.list_collections, None, token)
            time.return_value = 610
            self.assert_api_error(400, "invalid_request", session.list_collections, None, token)
            self.assert_api_error(400, "invalid_request", session.list_collections, None, next_token)

    def test_snapshot_caps_apply_across_resource_types_and_accounts(self):
        for name in ("First", "Second"):
            self.library.create_program(program(name))
            self.library.create_collection(CollectionWrite(name, ""))
        _, oldest = self.library.list_programs(1, None)
        for _ in range(4):
            self.library.list_collections(1, None)
        self.assert_api_error(400, "invalid_request", self.library.list_programs, None, oldest)

        _, oldest = self.library.list_programs(1, None)
        for index in range(4):
            account = self.database.create_account(f"User{index}", "fixture")
            other = self.database.library(account.id)
            other.create_program(program("First"))
            other.create_program(program("Second"))
            for _ in range(4):
                other.list_programs(1, None)
        self.assert_api_error(400, "invalid_request", self.library.list_programs, None, oldest)
