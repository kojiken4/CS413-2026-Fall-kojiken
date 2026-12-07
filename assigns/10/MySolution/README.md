# LAMBDA-studio · Assignment 10

LAMBDA-studio is a local app for saving LAMBDA programs and running ordered
test collections. Sign in to access your library. SQLite keeps accounts and
saved records across restarts. The browser sends saved case snapshots to the
packaged Assign07 LAMBDA3 service for execution.

The [project explanation](EXPLANATION.md), [slide deck with speaker notes](presentation/Assign10-presentation.pptx),
and [video presentation](presentation/Assign10-presentation.mp4) cover the design,
the walkthrough of a small LAMBDA3 example, and the test evidence.

## Setup and startup

Use Python 3.12 or later. Run the commands from `assigns/10/MySolution/` or
a standalone copy of that directory. Keep the virtual environment outside
the submission.

```sh
studio_venv="$(mktemp -d)"
python3 -m venv "$studio_venv"
source "$studio_venv/bin/activate"
python -m pip install -r requirements.txt
python -B -m flask --app studio_storage.studio:create_app run --host 127.0.0.1 --port 8001
```

| Interface | Default loopback address |
| --- | --- |
| Studio | [LAMBDA-studio](http://127.0.0.1:8001/) |
| Account forms | [Sign in](http://127.0.0.1:8001/signin) · [Register](http://127.0.0.1:8001/register) |
| REST API | `http://127.0.0.1:8001/api/v1` |
| Health check | [API health](http://127.0.0.1:8001/api/v1/health) |
| Assign07 JSON-RPC | `POST http://127.0.0.1:8001/rpc` |

Stop the app with Ctrl+C. The studio, REST API, and JSON-RPC endpoint share one
local HTTP process. Interpretation uses a time-limited worker subprocess.

| Environment variable | Default | Meaning |
| --- | --- | --- |
| `LAMBDA_STUDIO_ORIGIN` | `http://127.0.0.1:8001` | Exact browser origin used by the auth and CSRF checks. Set it to match any loopback host or port change. |
| `LAMBDA_STUDIO_DB` | `instance/studio.sqlite3` | SQLite database path. A relative override is relative to the server's working directory. Keep the file and its backups private. |
| `ASSIGN09_BROWSER_CHANNEL` | Playwright's bundled Chromium | Browser test override. Set to `chrome` to use installed Google Chrome. |

The loopback app uses an HttpOnly, host-only, `SameSite=Lax` session cookie.
HTTP authentication is limited to loopback. The origin configuration controls
the cookie and CSRF checks. See [API.md](API.md), [OpenAPI](openapi.yaml), and the
[Assign07 RPC contract](Assign07/RPC.md).

## Try the studio

1. Open the studio, choose **Create an account**, and register a test username
   with a new password. Use **Sign in** to open the studio.
2. Save a program named `Product` with source `6 * 7`. Reload the page and
   open **Product** to confirm the source was saved.
3. Create a collection named `Arithmetic`. Add and save these two cases.

   | Case | LAMBDA source | Expected outcome |
   | --- | --- | --- |
   | Product | `6 * 7` | Formatted value `42` |
   | Invalid addition | `1 + true` | Type error |

4. Select **Run collection**. Expect **2 passed, 0 failed.** Open each result
   to see the expected outcome, observed outcome, and source snapshot.
5. For a stale save, open the saved program in two tabs and save an edit in
   the first. The second tab keeps its draft and offers **Reload server copy**
   when it tries to save against the older revision.

When a session expires, sign in to the same account in the same tab to
recover the unsaved program or case draft. Retry the save after sign-in.
Refreshing or closing the tab discards unsaved edits.

## Accounts and retention

Usernames are 3–32 ASCII letters, digits, underscores, or hyphens, starting
with a letter or digit. The app trims surrounding whitespace and compares
usernames case-insensitively. Registration uses the same acknowledgement
when a valid username is already in use.

New passwords must contain 15–256 Unicode code points. The app supports
spaces, Unicode, password-manager autofill, and paste. It normalizes
passwords to NFC before hashing or verification and rejects common and
course-related choices. It stores salted Argon2id verifiers and limits
credential attempts by client IP and account. See [password and session
details](API.md#authentication-routes).

Sessions expire at 30 minutes idle or 12 hours absolute, and all sessions
end when the server restarts. Password change revokes other sessions and
rotates the current one. The classroom app has no email verification,
password reset, MFA, or account recovery. It does not verify a user's
real-world identity.

Accounts stay in SQLite for the life of the installation or until a restore
replaces the database. The app offers no account-deletion workflow or
automatic data or backup expiry. Individual library records can be deleted
through the supported library operations. Delete private backups according
to your retention needs. A backup retains the records it captured, even
after you delete those records from the live library.

## Tests

Install development dependencies in the same virtual environment. With no
browser override, install Playwright's Chromium.

```sh
python -m pip install -r requirements-dev.txt
python -m pip check
python -B -m playwright install chromium
python -B -m unittest discover -s tests -v
python -B -m unittest discover -s tests/browser -v
```

To use installed Chrome instead of downloading Chromium, run
`ASSIGN09_BROWSER_CHANNEL=chrome python -B -m unittest discover -s tests/browser -v`.
The suites create temporary databases and isolated accounts. See
[observed results and coverage](TESTING.md).

## Architecture

```mermaid
flowchart LR
    subgraph Browser
        Forms["Registration and sign-in forms"] --> AuthAdapter["Authentication adapter"]
        Editors["Program and collection editors"] --> StorageAdapter["Storage adapter"]
        Runner["Collection runner"] --> StorageAdapter
        StorageAdapter -->|"Session state and CSRF"| AuthAdapter
    end
    subgraph App["Local Flask application"]
        AuthAPI["Authentication routes"] --> Authentication["Authentication service"]
        Authentication --> Passwords["Argon2id password verifier"]
        Authentication --> Guards["Session, Origin, and CSRF checks"]
        Guards --> Sessions["Process-local sessions and CSRF contexts"]
        Authentication --> Database["SQLite accounts and per-user library"]
        Library["Versioned library REST API"] --> Guards
        Library --> Repository["Owner-scoped service and repository"]
        Repository --> Database
        RPC["Assign07 JSON-RPC"] --> Lambda["LAMBDA3 and interpretation worker"]
    end
    AuthAdapter --> AuthAPI
    StorageAdapter --> Library
    Runner -->|"Captured source via POST /rpc"| RPC
```

The REST API commits stored changes before returning success. The
collection runner reads one saved revision, submits each case's captured
source to JSON-RPC, and compares each response with its saved expectation.
Each displayed result retains the case ID and source snapshot from that
run. [API behavior](API.md) · [RPC behavior](Assign07/RPC.md)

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
