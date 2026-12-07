# Assignment 10 project explanation

LAMBDA-studio keeps each signed-in user's programs and test collections in
SQLite. The studio and its two HTTP interfaces share one Flask process on
loopback. The versioned REST API owns accounts and the library. The public
`POST /rpc` route runs the packaged Assign07 language pipeline. Its
interpretation worker runs in a separate subprocess.

The [slide deck with speaker notes](presentation/Assign10-presentation.pptx)
and [video presentation](presentation/Assign10-presentation.mp4) accompany this
report. The recording walks through `times(7)` from source to result and
explains the test evidence.

## Components and the path of a save

The browser's authentication adapter coordinates the forms, session status,
and CSRF tokens. The storage adapter translates editor actions into REST
requests and reads the returned record and ETag. The session cookie travels
through the browser's normal same-origin cookie handling.

For example, saving a new test case sends
`POST /api/v1/collections/{id}/cases` with the case write fields, the
collection's `If-Match`, and the session's `X-CSRF-Token`. The browser sends
the session cookie and `Origin`. The server resolves the account ID from the
session and validates the Origin and CSRF proof before opening the library.
The storage service looks up the collection within that account, verifies the
revision, and prepares the updated case sequence. SQLite commits the ordered
cases and parent revision together. The HTTP response returns `201` with the
updated collection and ETag. The editor uses that response as its new
baseline. [Architecture diagram](README.md#architecture) ·
[Browser storage adapter](studio_storage/web/storage.js) ·
[Library routes](studio_storage/http.py)

## Accounts, sessions, and authorization

### Credentials

Registration trims usernames and validates 3–32 ASCII characters. SQLite's
`NOCASE` uniqueness matches the allowed case-insensitive username alphabet.
The application assigns an opaque immutable ID. A valid registration gets
the same `202` acknowledgement whether it creates a row or encounters an
existing name. Existing credentials remain intact. Sign-in uses a generic
`401 invalid_credentials` for wrong credentials and unknown accounts.
Unknown or unusable verifier records take the dummy verification path where
appropriate.

New passwords require 15–256 Unicode code points after NFC normalization.
A raw input beyond 256 is rejected before hashing. The policy accepts spaces
and Unicode, has no required character classes, and rejects common and
course-related choices with guidance. The verifier encodes Argon2id version
and parameters, including a fresh salt. This setup uses 19 MiB, two
iterations, one lane, a 16-byte salt, and a 32-byte hash. A sequential local
benchmark measured median hash and verify times of 13.4 ms and 13.5 ms.
A four-operation semaphore limits simultaneous Argon2 work. Eligible older
verifiers are upgraded after a successful login.

Each credential action has its own fixed 60-second window with up to 30
attempts per direct client IP. A normalized account key adds a 250 ms delay
after five attempts without an account-wide rejection. The short client
window limits repeated hashing. The account delay adds friction without
letting a different client lock an account. These are local, process-level
controls with bounded history. [Policy and limits](API.md#authentication-routes) ·
[Password verifier](studio_storage/passwords.py) ·
[Attempt limiter](studio_storage/auth_state.py)

### Cookies and CSRF

A successful sign-in generates an opaque random 256-bit session value. The
process keeps its SHA-256 digest, its account ID, creation and activity times,
and CSRF context. Revocation removes the digest entry. The browser receives
an HttpOnly host-only cookie with `SameSite=Lax` and `Path=/`. HTTPS uses
`Secure` and the `__Host-` prefix. Plain HTTP is limited to the configured
loopback development origin and direct loopback clients.

`GET /api/v1/auth/csrf` establishes an anonymous context before registration
and sign-in. It accepts the configured Origin or a matching same-origin
browser signal when a GET omits Origin. The browser keeps the returned CSRF
token in memory. On each unsafe REST request, the server checks the exact
Origin and matches the supplied token to the anonymous or authenticated
context. The token expires after 15 minutes. A successful login consumes the
old context and issues a session-bound token. Logout revokes the server-side
entry and clears the cookie. `/auth/me` returns only the public account ID
and username. Password change verifies the current password, updates the
verifier, revokes the other sessions, and rotates the caller's cookie and
token. The authentication service rechecks the observed verifier under a
lock before issuing a login session, so a password change wins over an
in-flight verification of the old password.

Idle expiry is 30 minutes and absolute expiry is 12 hours. Restart ends
every session because session state lives in process memory. This makes local
restart behavior and backup treatment predictable. Persisting sessions would
preserve sign-in across normal restarts, but restoring a database would then
also need a separate revocation strategy. Passwords, password verifiers,
raw session values and CSRF tokens stay out of logs. The application stores
neither session IDs nor passwords in JavaScript-readable storage.
[Authentication service](studio_storage/auth.py) ·
[Session and CSRF transport](studio_storage/auth_http.py) ·
[Session state](studio_storage/auth_state.py)

### Ownership and negative cases

A session establishes the account identity. Every library lookup also checks
the target's owner. The server passes only the session's immutable account ID
to the storage service, including for lists and nested cases. Creating the
same program name in two accounts succeeds. Finding a program owned by
another account produces the same `404` body as an unknown program, even
when the requester sends an invalid or stale ETag. Session failures return
`401` and invalid CSRF proof with a valid session returns `403`. An
authenticated client cannot supply an owner in the write payload. The
cross-account test first saves data as one account, then compares requests
for its IDs with requests for missing IDs as a different account.
[Ownership and status tests](tests/test_library_security.py)

## REST, storage, and recovery

The API exposes program and collection lists and records under `/api/v1`.
Cases use routes nested under their parent collection. Write bodies accept
only the schema fields, sources are bounded in UTF-8 bytes, and errors have
an `error.code` and `error.message` envelope. Programs and collections begin
at revision 1. Case changes increment the collection revision. Record
responses include a strong decimal ETag such as `"2"`. A stale `If-Match`
gets `409 revision_conflict` and the current revision after the owner check.
An existing target without a required precondition gets `428`.

Each list chain reads an immutable snapshot in creation order. Updates or
deletes after capture cannot alter its pages. The cursor binds account,
resource, offset, and page size. Snapshots expire after ten minutes or on
eviction or restart. The process retains up to four per account and 16
overall. The 500-record limit counts programs, collections and cases for
one account, and a collection holds at most 50 cases.

| Storage | Representation |
| --- | --- |
| `accounts` | Opaque ID, unique case-insensitive username, encoded password verifier |
| `programs` | Owner ID, source and metadata, creation order, revision and UTC timestamps |
| `collections` | Owner ID, metadata, creation order, revision and UTC timestamps |
| `cases` | Composite foreign key for owner and collection, stable case ID, position, source and expectation |
| In-process state | Session digests and expiry, anonymous CSRF contexts, throttling and immutable cursor snapshots |

SQLite keeps deployment to one local file with transactions and foreign-key
enforcement. `BEGIN IMMEDIATE` acquires the write lock before the reads used
for revision, capacity, and uniqueness checks. SQLite evaluates the write
and commits before the service returns success. The write lock serializes
same-revision edits, so at most one succeeds. Cases and their parent
revision share one transaction. SQLite uses a `DELETE` rollback journal,
`synchronous=EXTRA`, and foreign keys on each connection. Schema setup runs
in a transaction and records `user_version=1`.
[API contract](API.md) · [Version 1 schema](studio_storage/schema_v1.sql) ·
[SQLite repository](studio_storage/sqlite_store.py)

The recovery tests kill a real writer on either side of the commit. Before
commit, reopen recovers revision 2 with one case. After commit, reopen sees
revision 3 with both complete cases, even though the original client never
received its response. SQLite integrity and foreign-key checks pass in both
cases. Online backup copies committed state through SQLite's backup API.
Restore happens offline, validates a staged copy's schema and integrity
before replacing the live file, and leaves an invalid candidate separate
from live data. Account data and password verifiers reflect the snapshot.
The restarted process accepts no old sessions.
[Recovery commands](README.md#database-backup-and-recovery) ·
[Recovery tests](tests/test_recovery.py)

## LAMBDA3 source-to-result trace

Use this source to show a function that closes over a variable.

```text
let base = 6; times = lam (x) => base * x in times(7) end
```

**Scanning.** `_tokens` matches the source from left to right, classifies
literals, names, keywords, and symbols, and records offsets for diagnostics.
It skips whitespace and comments and emits `EOF`. The opening tokens are
`let`, `name("base")`, `=`, `int("6")`, and `;`. In the lambda body,
the scanner emits `name("base")`, `*`, and `name("x")`.

**Parsing.** Recursive descent gives multiplication precedence over
addition. Postfix parsing recognizes `times(7)` as application. The parser
requires exactly one expression ending at EOF. The checked tree below
preserves the observed constructor names. It abbreviates the linked
declaration list and omits default dataclass fields.

```text
D0Elets(
  [D0Cval('base', D0Eint(6)),
   D0Cval('times', D0Elam('x', D0Eop2('*', D0Evar('base'), D0Evar('x'))))],
  D0Eapp(D0Evar('times'), D0Eint(7)))
```

**Static typing.** The checker binds `base` to `TSint()`. The unannotated
lambda parameter `x` begins as a fresh type metavariable. The multiplication
rule unifies both operands with `sint` and returns `sint`. The resulting
function type is `sint -> sint`. Application checks `7` against that function
argument and resolves the result to `TSint()`, displayed as `sint`.
The solver tracks substitutions and rejects incompatible types and infinite
types. For `1 + true`, `true` has type `bool`, so the integer operand rule
raises a type error. Invalid syntax such as `if then` fails in the parser
with a location before the evaluator runs.

**Evaluation.** Evaluation is call-by-value. First, `base` becomes
`D0Vint(6)` in an environment frame. Evaluating `lam` produces `D0Vlam`
with that lexical environment and the lambda expression. The application
looks up `times`, evaluates `7` to `D0Vint(7)`, and extends the closure's
environment with `x` mapped to that value. Variable lookup walks linked
`ENVcns` frames from the top until it finds the binding. Multiplication
reads `base=6` from the captured frame and `x=7` from the call frame. It
returns `D0Vint(arg1=42)`, which `d0val_format` prints as `42`.
A recursive function value also binds its own name when applied.
Conditionals evaluate the selected branch. Explicit lazy values defer
their thunk until first force and memoize the result.
[Packaged LAMBDA3 implementation](runtime/assign07/LAMBDA3/lambda3.py)

### Compilation and JSON-RPC

Both compiler targets consume the checked AST, introduce named temporaries
and emit a self-contained program with language runtime helpers. The
following excerpts show the generated closure and call. The actual generated
programs both yielded `42` when run locally.

| Python | JavaScript |
| --- | --- |
| `_v1 = 6` | `let _v1 = 6;` |
| `def _v2(_a1):` | `function _v2(_a1) {` |
| `_v3 = (_v1 * _a1)` | `let _v3 = (_v1 * _a1);` |
| `return _v3` | `return _v3;` |
| `_v4 = 7` and `_v5 = _v2(_v4)` | `let _v4 = 7;` and `let _v5 = _v2(_v4);` |

`lambda.typecheck` returns the formatted type. `lambda.interpret` runs the
parse, type-check, and evaluation pipeline in a worker with a two-second
deadline. `lambda.compile` parses and checks the expression and returns
generated Python or JavaScript source. The dispatcher checks the JSON-RPC
envelope and named parameter object. Source is bounded to 16,384 UTF-8 bytes
and the transport bounds the body and batch size. Parser errors use
`-32010` with an available line and column, type errors use `-32011`, and
interpretation timeouts use `-32012`. The trace returned
`{"type":"sint","value":"42"}` through the real RPC service.
[RPC contract](Assign07/RPC.md) ·
[Dispatcher](runtime/assign07/MySolution/lambda_rpc/dispatcher.py) ·
[Language service](runtime/assign07/MySolution/lambda_rpc/service.py)

## Test evidence

The end-to-end browser test registered a temporary account, signed in through
the studio forms, saved `6 * 7`, reloaded the page, and reopened the saved
program. It then ran a collection with two cases. Real LAMBDA3 produced the
formatted value `42` for `6 * 7` and a type error for `1 + true`. Both cases
matched their saved expectations.

The expiry test advanced the server clock and received a real HTTP `401`
while both editors contained unsaved work. Signing in to the same account
restored both drafts. The test then checked that the saved revision had not
changed and saved each draft explicitly. [Studio browser tests](tests/browser/test_studio_auth.py)

CRUD stores source and expectations as data. The runner reads one saved
collection revision before invoking RPC for its cases. Each result retains
the ID and source from that revision. The browser test pauses a real RPC
reply, saves a newer case revision, and sees the original snapshot in the
result. Separating execution from writes keeps transport or interpreter
failures from changing the stored collection.

| Layer | Evidence and what it establishes |
| --- | --- |
| Authentication | Generic failures and verifier handling are exercised through HTTP. The password-change race test verifies an old credential cannot issue a new session after replacement. |
| Authorization and REST | Every library route is tested against invalid sessions. Paired requests compare cross-account results with unknown IDs. Same-ETag writes yield one winner and one conflict. |
| Persistence and recovery | An online backup excludes uncommitted changes. Process kills before and after commit yield complete states. Invalid restore candidates leave live data in place. |
| Browser and RPC | The real forms and Argon2id-backed API pass the saved-program and value/error collection flow. Tests preserve drafts through reauthentication and preserve captured case source across edits. |

A fresh installation passed 59 automated tests and 17 Chrome tests.
OpenAPI validation matched all 20 REST operations and `POST /rpc` to the
running route map. The browser tests use a controlled clock for session
expiry. The RPC timeout test simulates the worker timeout, and crash tests
kill real subprocesses at controlled transaction boundaries. The suite
does not measure power-loss recovery. [Observed results and named tests](TESTING.md)

## Limits and next improvement

The required target is a single local process. Sessions and throttle
history expire on restart. Drafts live only in their current tab. The
application has no email verification, password reset, account recovery,
or MFA. SQLite serializes writers, and backups are private local files
that contain password verifiers. Verification covered installed Chrome
on macOS and local Flask, with HTTPS cookie attributes checked through
the HTTP test client.

My next improvement would be to move RPC type checking and compilation into
bounded worker processes. They currently execute synchronously under the
input-size cap. Giving them their own CPU and memory limits would bound
resource use for expensive valid inputs and keep the REST process responsive.

I manually audited the source, tests, and documentation before each
checkpoint commit and confirmed the changes were ready against Assign10.
[AI use and manual review](AI-TRANSCRIPT.md)
