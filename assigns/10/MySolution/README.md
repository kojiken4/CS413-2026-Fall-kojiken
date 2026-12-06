# LAMBDA-studio · Assignment 10

## Database backup and recovery

Run these commands from `MySolution/` in the project's Python environment.
Use the same SQLite path as the studio. The default is
`instance/studio.sqlite3` and `LAMBDA_STUDIO_DB` overrides it.

### Check and back up the database

The `check` command verifies the Assign10 schema version and structure, runs
`PRAGMA integrity_check` and `PRAGMA foreign_key_check`, and returns a nonzero
status if any check fails.

Create backups in a directory accessible only to your local account,
outside the live database and the submission. Keep the studio running
during backup if needed. The tool uses SQLite's online backup API to copy
committed data, validates the copy, and publishes it with mode `0600` on
POSIX. Use a new filename for each backup.
[SQLite Online Backup API](https://sqlite.org/backup.html)

```sh
studio_db="${LAMBDA_STUDIO_DB:-instance/studio.sqlite3}"
studio_archive="$HOME/.lambda-studio-backups"
mkdir -p "$studio_archive"
chmod 700 "$studio_archive"
studio_backup="$studio_archive/studio-$(date -u +%Y%m%dT%H%M%SZ).sqlite3"

python -B -m studio_storage.recovery check "$studio_db"
python -B -m studio_storage.recovery backup "$studio_db" "$studio_backup"
python -B -m studio_storage.recovery check "$studio_backup"
```

The backup contains account records and Argon2id password verifiers as well as
library data. Keep it private. The tool copies only the SQLite database.
Session IDs, CSRF tokens, and deployment or environment files stay outside
the backup. Keep the backup until you verify a newer copy and no longer
need its recovery point.

### Restore a verified backup

1. Stop the studio and every other SQLite client using the live database.
   Keep them stopped through the final check. If the live database still
   passes verification, back it up to a separate unused file first so you
   can return to its current state.
2. Set `studio_backup` to the path of the copy you intend to restore. Ensure
   the live database's parent directory exists and is private. Run the
   candidate check, restore, and final database check below.
3. Restart the studio and sign in again. Confirm the account, program
   revisions, and collection cases you expected to recover. Restoring a
   snapshot also restores its account and password-verifier state. Use the
   credentials valid for that snapshot. Existing sessions and pagination
   cursors expire on restart.

```sh
python -B -m studio_storage.recovery check "$studio_backup"
python -B -m studio_storage.recovery restore "$studio_backup" "$studio_db" --offline
python -B -m studio_storage.recovery check "$studio_db"
```

The `--offline` flag confirms that you have stopped the clients. The tool
checks for SQLite sidecars, copies the backup to a private staging directory
beside the live file, validates that copy, and replaces the live file with
an atomic rename. A candidate that fails validation leaves the live file
in place.

### After an application crash

Keep the database and any `-journal` file together. Start the studio with
the same database path so SQLite can finish rollback recovery. Then run
`check` and review the saved collection and its revision. A mutation
interrupted before commit leaves the previous state. A commit completed
before the process exited remains present even if the client never saw a
response. [SQLite rollback recovery](https://sqlite.org/atomiccommit.html#section_4)

If the studio cannot open the database or the integrity check fails, stop
all clients and preserve the database and any sidecars together in a
private quarantine directory. Restore the last verified backup to the
original database path. Keep the quarantined files until you verify the
restored data.
