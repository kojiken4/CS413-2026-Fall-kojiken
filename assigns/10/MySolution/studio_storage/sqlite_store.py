"""Persist accounts and owner-bound library records on a local filesystem."""

import sqlite3
from collections import defaultdict
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from os import O_CREAT, O_EXCL, O_WRONLY, close, open as open_file
from pathlib import Path
from threading import local
from uuid import uuid4

from .models import Case, Collection, ErrorExpectation, Program, ValueExpectation
from .pagination import Paginator, SnapshotLimits
from .service import StorageService

SCHEMA_VERSION = 1
SCHEMA_PATH = Path(__file__).with_name("schema_v1.sql")


@dataclass(frozen=True, slots=True)
class Account:
    id: str
    username: str
    password_verifier: str = field(repr=False)


class SQLiteDatabase:
    def __init__(self, path: Path) -> None:
        self._path = path.resolve()
        self._pages = Paginator[Program | Collection](SnapshotLimits())
        try:
            close(open_file(self._path, O_CREAT | O_EXCL | O_WRONLY, 0o600))
        except FileExistsError:
            pass
        with closing(self._connect()) as connection:
            mode = connection.execute("PRAGMA journal_mode = DELETE").fetchone()[0]
            if mode != "delete":
                raise RuntimeError("Could not enable SQLite rollback journaling.")
        with self.transaction(write=True) as connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                connection.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
            elif version != SCHEMA_VERSION:
                raise RuntimeError("Unsupported SQLite schema version.")

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, timeout=5, autocommit=True)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA synchronous = EXTRA")
        except BaseException:
            connection.close()
            raise
        return connection

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with closing(self._connect()) as connection:
            # Acquire the writer lock before any read used to decide a mutation.
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield connection
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise

    def library(self, account_id: str) -> StorageService:
        return StorageService(SQLiteStore(self, account_id), pages=self._pages, owner_id=account_id)

    def create_account(self, username: str, password_verifier: str) -> Account | None:
        account = Account(uuid4().hex, username, password_verifier)
        with self.transaction(write=True) as connection:
            result = connection.execute(
                """INSERT INTO accounts (id, username, password_verifier) VALUES (?, ?, ?)
                   ON CONFLICT (username) DO NOTHING""",
                (account.id, account.username, account.password_verifier),
            )
            return account if result.rowcount == 1 else None

    def find_account_by_username(self, username: str) -> Account | None:
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT id, username, password_verifier FROM accounts WHERE username = ?", (username,),
            ).fetchone()
            return Account(**dict(row)) if row is not None else None

    def find_account_by_id(self, account_id: str) -> Account | None:
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT id, username, password_verifier FROM accounts WHERE id = ?", (account_id,),
            ).fetchone()
            return Account(**dict(row)) if row is not None else None

    def replace_password_verifier(self, account_id: str, previous: str, replacement: str) -> bool:
        with self.transaction(write=True) as connection:
            result = connection.execute(
                "UPDATE accounts SET password_verifier = ? WHERE id = ? AND password_verifier = ?",
                (replacement, account_id, previous),
            )
            return result.rowcount == 1


class SQLiteStore:
    """Adapt an account's SQLite records to the existing storage service."""

    def __init__(self, database: SQLiteDatabase, owner_id: str) -> None:
        self._database = database
        self._owner_id = owner_id
        self._current = local()

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[None]:
        if hasattr(self._current, "connection"):
            raise RuntimeError("Nested library transactions are unsupported.")
        with self._database.transaction(write=write) as connection:
            self._current.connection = connection
            try:
                yield
            finally:
                del self._current.connection

    @property
    def _connection(self) -> sqlite3.Connection:
        return self._current.connection

    def get_program(self, program_id: str) -> Program | None:
        row = self._connection.execute(
            """SELECT id, name, source, description, created_at, updated_at, revision
               FROM programs WHERE owner_id = ? AND id = ?""",
            (self._owner_id, program_id),
        ).fetchone()
        return Program(**dict(row)) if row is not None else None

    def list_programs(self) -> tuple[Program, ...]:
        rows = self._connection.execute(
            """SELECT id, name, source, description, created_at, updated_at, revision
               FROM programs WHERE owner_id = ? ORDER BY sequence""",
            (self._owner_id,),
        )
        return tuple(Program(**dict(row)) for row in rows)

    def save_program(self, program: Program) -> None:
        self._connection.execute(
            """INSERT INTO programs (owner_id, id, name, source, description, created_at, updated_at, revision)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (owner_id, id) DO UPDATE SET
                   name = excluded.name, source = excluded.source, description = excluded.description,
                   updated_at = excluded.updated_at, revision = excluded.revision""",
            (self._owner_id, program.id, program.name, program.source, program.description,
             program.created_at, program.updated_at, program.revision),
        )

    def remove_program(self, program_id: str) -> None:
        self._connection.execute(
            "DELETE FROM programs WHERE owner_id = ? AND id = ?", (self._owner_id, program_id),
        )

    def get_collection(self, collection_id: str) -> Collection | None:
        row = self._connection.execute(
            """SELECT id, name, description, created_at, updated_at, revision
               FROM collections WHERE owner_id = ? AND id = ?""",
            (self._owner_id, collection_id),
        ).fetchone()
        if row is None:
            return None
        cases = self._connection.execute(
            """SELECT id, name, source, description, expected_kind, expected_text
               FROM cases WHERE owner_id = ? AND collection_id = ? ORDER BY position""",
            (self._owner_id, collection_id),
        )
        return Collection(**dict(row), cases=tuple(_read_case(case) for case in cases))

    def list_collections(self) -> tuple[Collection, ...]:
        rows = self._connection.execute(
            """SELECT collection_id, id, name, source, description, expected_kind, expected_text
               FROM cases WHERE owner_id = ? ORDER BY collection_id, position""",
            (self._owner_id,),
        )
        cases: dict[str, list[Case]] = defaultdict(list)
        for row in rows:
            cases[row["collection_id"]].append(_read_case(row))

        collections = self._connection.execute(
            """SELECT id, name, description, created_at, updated_at, revision
               FROM collections WHERE owner_id = ? ORDER BY sequence""",
            (self._owner_id,),
        )
        return tuple(Collection(**dict(row), cases=tuple(cases[row["id"]])) for row in collections)

    def save_collection(self, collection: Collection) -> None:
        self._connection.execute(
            """INSERT INTO collections (owner_id, id, name, description, created_at, updated_at, revision)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (owner_id, id) DO UPDATE SET
                   name = excluded.name, description = excluded.description,
                   updated_at = excluded.updated_at, revision = excluded.revision""",
            (self._owner_id, collection.id, collection.name, collection.description,
             collection.created_at, collection.updated_at, collection.revision),
        )
        # Replace the ordered rows under the same transaction as the parent revision.
        self._connection.execute(
            "DELETE FROM cases WHERE owner_id = ? AND collection_id = ?", (self._owner_id, collection.id),
        )
        self._connection.executemany(
            """INSERT INTO cases (owner_id, collection_id, id, position, name, source, description,
                                  expected_kind, expected_text)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ((self._owner_id, collection.id, case.id, position, case.name, case.source,
              case.description, *_write_expectation(case)) for position, case in enumerate(collection.cases)),
        )

    def remove_collection(self, collection_id: str) -> None:
        self._connection.execute(
            "DELETE FROM collections WHERE owner_id = ? AND id = ?", (self._owner_id, collection_id),
        )

    def record_count(self) -> int:
        return self._connection.execute(
            """SELECT (SELECT COUNT(*) FROM programs WHERE owner_id = :owner)
                    + (SELECT COUNT(*) FROM collections WHERE owner_id = :owner)
                    + (SELECT COUNT(*) FROM cases WHERE owner_id = :owner)""",
            {"owner": self._owner_id},
        ).fetchone()[0]


def _write_expectation(case: Case) -> tuple[str, str]:
    match case.expected:
        case ValueExpectation(value):
            return "value", value
        case ErrorExpectation(category):
            return "error", category


def _read_case(row: sqlite3.Row) -> Case:
    match row["expected_kind"], row["expected_text"]:
        case "value", value:
            expectation = ValueExpectation(value)
        case "error", ("syntax" | "type") as category:
            expectation = ErrorExpectation(category)
        case _:
            raise RuntimeError("Invalid stored case expectation.")
    return Case(row["id"], row["name"], row["source"], expectation, row["description"])
