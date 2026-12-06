"""Create validated SQLite backups and restore them while the app is stopped."""

import argparse
import os
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory, mkstemp
from time import monotonic

from .sqlite_store import SCHEMA_PATH, SCHEMA_VERSION

BACKUP_TIMEOUT = 30
SIDECAR_SUFFIXES = ("-journal", "-wal", "-shm")


class RecoveryError(Exception):
    """A diagnostic safe to show without database contents."""


def _read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, autocommit=True)


def _schema(connection: sqlite3.Connection) -> list[tuple]:
    return connection.execute("""
        SELECT type, name, tbl_name, sql FROM sqlite_schema
        WHERE name NOT GLOB 'sqlite_*' ORDER BY type, name
    """).fetchall()


def check_database(path: Path) -> None:
    """Verify the Assign10 schema, database integrity, and ownership references."""
    with closing(_read_only(path.resolve())) as database:
        database.execute("BEGIN")
        version = database.execute("PRAGMA user_version").fetchone()[0]
        if version != SCHEMA_VERSION:
            raise RecoveryError(f"Expected Assign10 schema version {SCHEMA_VERSION}.")
        if database.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise RecoveryError("SQLite integrity_check failed.")
        with closing(sqlite3.connect(":memory:", autocommit=True)) as reference:
            reference.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
            if _schema(database) != _schema(reference):
                raise RecoveryError("Database schema does not match the Assign10 schema.")
        if database.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise RecoveryError("SQLite foreign_key_check failed.")


def _require_distinct(source: Path, destination: Path) -> None:
    if source == destination or (destination.exists() and source.samefile(destination)):
        raise RecoveryError("Use separate files for the source and destination.")


def _require_no_sidecars(path: Path) -> None:
    if any(os.path.lexists(str(path) + suffix) for suffix in SIDECAR_SUFFIXES):
        raise RecoveryError("The live path has SQLite journal files. Preserve them and follow the recovery instructions.")


@contextmanager
def _verified_copy(source: Path, parent: Path) -> Iterator[Path]:
    """Stage a private SQLite snapshot beside its destination and validate it."""
    deadline = monotonic() + BACKUP_TIMEOUT

    def limit_time(status: int, _remaining: int, _total: int) -> None:
        if status != sqlite3.SQLITE_DONE and monotonic() >= deadline:
            raise RecoveryError("SQLite backup timed out. Try again when database activity is lower.")

    with TemporaryDirectory(prefix=".studio-recovery-", dir=parent) as workdir:
        fd, name = mkstemp(suffix=".sqlite3", dir=workdir)
        os.close(fd)
        staged = Path(name)
        with closing(_read_only(source)) as current:
            with closing(sqlite3.connect(staged, autocommit=True)) as target:
                target.execute("PRAGMA synchronous = EXTRA")
                current.backup(target, pages=128, sleep=0.05, progress=limit_time)
        check_database(staged)
        with staged.open("rb+") as finished:
            os.fsync(finished.fileno())
        yield staged


def _sync_directory(path: Path) -> None:
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def create_backup(database: Path, backup: Path) -> None:
    database = database.resolve()
    if os.path.lexists(backup):
        raise RecoveryError("Choose an unused backup filename.")
    backup = backup.resolve()
    _require_distinct(database, backup)
    with _verified_copy(database, backup.parent) as staged:
        # Publishing a hard link cannot overwrite an existing backup, even if
        # a second backup process tried to use the same filename.
        os.link(staged, backup)
        _sync_directory(backup.parent)


def restore_backup(backup: Path, database: Path, *, offline: bool = False) -> None:
    if not offline:
        raise RecoveryError("Stop the studio and all other SQLite clients, then pass --offline.")
    if database.is_symlink():
        raise RecoveryError("Pass the live database file path directly for restore.")
    backup = backup.resolve()
    database = database.resolve()
    _require_distinct(backup, database)
    _require_no_sidecars(database)
    with _verified_copy(backup, database.parent) as staged:
        _require_no_sidecars(database)
        os.replace(staged, database)
        _sync_directory(database.parent)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="validate an Assign10 database")
    check.add_argument("database", type=Path)
    backup = commands.add_parser("backup", help="copy and validate a live database")
    backup.add_argument("database", type=Path)
    backup.add_argument("backup", type=Path)
    restore = commands.add_parser("restore", help="replace the live file after shutting down the studio")
    restore.add_argument("backup", type=Path)
    restore.add_argument("database", type=Path)
    restore.add_argument("--offline", action="store_true", help="confirm the studio and other clients are stopped")
    args = parser.parse_args(argv)

    try:
        if args.command == "check":
            check_database(args.database)
            print("Assign10 schema, integrity_check, and foreign_key_check passed.")
        elif args.command == "backup":
            create_backup(args.database, args.backup)
            print("Backup created and verified.")
        else:
            restore_backup(args.backup, args.database, offline=args.offline)
            print("Verified backup restored.")
    except RecoveryError as error:
        print(f"Recovery failed: {error}", file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error):
        print("Recovery failed: SQLite or filesystem error. Check files, permissions, and available space.",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
