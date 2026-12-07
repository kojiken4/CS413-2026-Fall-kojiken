# LAMBDA-studio HTTP API v1

This is the contract for the completed Assign10 application. The local
application origin is `http://127.0.0.1:8001`. The studio, its authentication
pages and assets (`/`, `/signin`, `/register`, and `/studio/...`), REST API,
and Assign07 RPC share that origin. See [OpenAPI](openapi.yaml) for schemas
and status codes and the [Assign07 RPC contract](Assign07/RPC.md) for the
separate public `POST /rpc` endpoint.

`LAMBDA_STUDIO_ORIGIN` sets the exact application origin and defaults to
`http://127.0.0.1:8001`. Use that origin in the browser when running the
default loopback server. `LAMBDA_STUDIO_DB` sets the SQLite file path. It
defaults to `instance/studio.sqlite3` when running from `MySolution/`.

Send request bodies as UTF-8 JSON with `Content-Type: application/json`.
REST responses with bodies are JSON. A `204` has an empty body. API errors
never redirect the browser to a sign-in page.

## Authentication routes

All routes in the two tables are relative to `/api/v1`.

| Method and path | Access | Request | Success |
| --- | --- | --- | --- |
| `GET /health` | Public | No body | `200 {"status":"ok","version":"1.0"}` |
| `GET /auth/csrf` | Public, same-origin bootstrap | No body | `200 {"csrf_token":"<token>"}`, with a context cookie when anonymous |
| `POST /auth/register` | Pre-auth, Origin and CSRF required | `{"username":"…","password":"…"}` | `202 {"message":"If registration was accepted, you can now sign in."}` |
| `POST /auth/login` | Pre-auth, Origin and CSRF required | `{"username":"…","password":"…"}` | `200 {"csrf_token":"<token>"}` and a fresh session cookie |
| `POST /auth/logout` | Session, Origin and CSRF required | No body | `204` and session cookie cleared |
| `GET /auth/me` | Session required | No body | `200 {"id":"<account-id>","username":"<username>"}` |
| `PUT /auth/password` | Session, Origin and CSRF required | `{"current_password":"…","new_password":"…"}` | `200 {"csrf_token":"<token>"}` and a rotated session cookie |

Auth request objects accept only the listed fields. Usernames are trimmed and
compared case-insensitively. After trimming, they must match
`[A-Za-z0-9][A-Za-z0-9_-]{2,31}`. Registration returns the same acknowledgement
for a valid new username and a valid username already in use. It does not
change an existing account. Invalid fields and rejected passwords get
validation feedback without disclosing whether the username exists.
Unknown usernames and incorrect passwords receive the same sign-in failure.

Passwords are NFC-normalized before hashing and comparison. New passwords
must have 15–256 Unicode code points after normalization. Inputs exceeding
256 code points before normalization are rejected before hashing. Unicode,
printable characters and spaces are accepted without composition rules or
truncation. The classroom blocklist includes `123456789012345`,
`1234567890123456`, `12345678901234567890`, `passwordpassword`,
`password123456789`, `qwertyuiopasdfgh`, `letmeinletmeinletmein`, and
`correct horse battery staple`. It also checks the username, `lambda-studio`,
`lambdastudio`, `cs413`, and `boston university`. Comparisons ignore case and
also reject repeats of blocked terms with separators or digits removed when
the remaining term contains letters. Rejected choices receive `400` with
guidance to choose a different password.

The Argon2id verifier uses 19 MiB, two iterations, one lane, a fresh
16-byte salt, and a 32-byte hash. It records those settings with each
verifier and upgrades eligible older verifiers after successful sign-in.
On the target macOS arm64 machine with Python 3.15 and argon2-cffi 25.1.0,
12 sequential hash-and-verify pairs measured with a monotonic performance
clock gave median times of 13.4 ms per hash and 13.5 ms per verification.
At most four Argon2 operations run at once inside one application process.

Registration, sign-in, and password change have separate fixed 60-second
attempt windows. Each permits 30 attempts per direct client IP and returns
`429` with `Retry-After` when exhausted. After five attempts in a window for
the same normalized username, or account ID for password change, each
additional attempt is delayed 250 ms. An account key alone cannot reject
an attempt. The service ignores forwarded client addresses and keeps a
bounded, process-local history. Email verification, password reset, account
recovery, MFA, and social login are outside the local account system.

## Session cookies and CSRF

The session cookie is `lambda_session` during explicitly configured loopback
HTTP development and `__Host-lambda_session` over HTTPS. Cookies use
`HttpOnly; SameSite=Lax; Path=/`, omit `Domain`, and include `Secure` over
HTTPS. Configure the HTTP origin explicitly and bind the server to loopback
for development. Loopback HTTP checks the direct peer address. The server
stores only a verifier of the opaque 256-bit session value.
Sessions expire after 30 minutes idle or 12 hours absolute, whichever comes
first. Protected requests that pass authentication refresh idle activity
without extending the absolute expiry. Restart invalidates every session.
Sign-in rotates any existing session, sign-out revokes it, and password
change revokes the other sessions and replaces the current session. At
most 1,024 live sessions and 1,024 anonymous contexts are kept per process.
On exhaustion, creation evicts the oldest entry after dropping expired
entries.

The bootstrap validates the configured origin. If `Origin` is absent on a
bootstrap GET, the server requires a same-origin browser signal, using an
exact-origin `Referer` or `Sec-Fetch-Site: same-origin`. A supplied
cross-origin signal fails the check. The server binds the token to the current
session or, before login, to an anonymous context identified by an HttpOnly
`lambda_csrf_context` cookie on loopback or `__Host-lambda_csrf_context` on HTTPS.
The token lasts at most 15 minutes. Auth responses containing tokens use
`Cache-Control: no-store`.

The browser reads `csrf_token` from the bootstrap, login, or password change
JSON response and keeps it in memory. For every REST mutation, send exactly
one `X-CSRF-Token: <token>` header, where `<token>` is the 43-character
unpadded base64url value returned by the server, without a prefix or quotes.
Unsafe requests also require an `Origin` header matching the configured
scheme, host, and port. After login or password change the browser replaces
its token and the server rejects the old context. A protected call with
no valid session receives `401`. After authentication, a failed Origin or
CSRF check receives `403` before any library access. Missing or invalid
pre-auth CSRF and Origin checks also receive `403`.

The studio keeps unsaved program and case edits in the current tab while a
session-expiry prompt is shown. Signing in to the same account restores the
editor and its original revision. The user can retry the save explicitly.
Signing in to a different account opens a fresh workspace. Refreshing or
closing the tab discards unsaved state. A failed CSRF check leaves the draft
intact and refreshes the token on the next attempted write.

## Library routes

Every operation requires a valid session. POST, PUT, and DELETE additionally
require CSRF and Origin checks. The server derives the owner from the session's
immutable account ID. It does not accept an owner from the request. Cases
belong to their parent collection. Requests for another owner's record
return the same `404` as unknown records, before evaluating `If-Match`.
Library responses use `Cache-Control: no-store`.
The `If-Match` column identifies the record whose ETag the client must send.

| Method and path | Request body or query | `If-Match` | Success |
| --- | --- | --- | --- |
| `POST /programs` | Program write | — | `201` program envelope and ETag |
| `GET /programs` | `limit`, `cursor` | — | `200` program page |
| `GET /programs/{id}` | — | — | `200` program envelope and ETag |
| `PUT /programs/{id}` | Program write | Program | `200` program envelope and updated ETag |
| `DELETE /programs/{id}` | — | Program | `204` |
| `POST /collections` | Collection write | — | `201` collection envelope and ETag |
| `GET /collections` | `limit`, `cursor` | — | `200` collection page |
| `GET /collections/{id}` | — | — | `200` collection envelope and ETag |
| `PUT /collections/{id}` | Collection write | Collection | `200` collection envelope and updated ETag |
| `DELETE /collections/{id}` | — | Collection | `204` |
| `POST /collections/{id}/cases` | Case write | Collection | `201` collection envelope and updated ETag |
| `PUT /collections/{id}/cases/{case_id}` | Case write | Collection | `200` collection envelope and updated ETag |
| `DELETE /collections/{id}/cases/{case_id}` | — | Collection | `200` collection envelope and updated ETag |

## Records and writes

| Record | Fields in response | Required write fields |
| --- | --- | --- |
| Program | `id`, `name`, `source`, `description`, `created_at`, `updated_at`, `revision` | `name`, `source` |
| Collection | `id`, `name`, `description`, `created_at`, `updated_at`, `revision`, `cases` | `name` |
| Case | `id`, `name`, `source`, `expected`, `description` | `name`, `source`, `expected` |

- Each write is a JSON object. Every write accepts an optional string
  `description` and stores an empty string when it is omitted. Unknown keys,
  including server-managed fields, cause a `400`.
- IDs are opaque strings assigned by the service. Use returned IDs in URLs.
  A case ID identifies a case within its collection. Timestamps are ISO 8601
  UTC strings ending in `Z`. Revisions are positive integers.
- Names must be strings with at least one non-whitespace character. The
  service stores the trimmed name and compares it case-sensitively. Uniqueness
  applies per account to programs and collections separately, and within each
  owned collection to its cases. Source must be a nonblank string and is stored exactly as sent.
- The record envelopes are `{"program": <program>}` and
  `{"collection": <collection>}`. A page is
  `{"items": [<record>, ...], "next_cursor": <string or null>}`, with full
  records in `items`. Collection records always include their ordered cases.
- A new collection has an empty `cases` array. Collection PUT replaces only
  metadata. Case POST appends a case, PUT replaces it in place and preserves
  its ID, and DELETE removes it while preserving the remaining order.
  Deleting a collection removes its cases from live storage.
- Each case stores its own source snapshot. Changes to a program, including
  deletion, leave saved cases unaffected.

The `expected` field accepts exactly one of these JSON shapes.

| Expectation | JSON | Pass condition in the studio |
| --- | --- | --- |
| Formatted value | `{"kind":"value","value":"42"}` | LAMBDA3 succeeds and its formatted value exactly equals the stored string. |
| Syntax error | `{"kind":"error","category":"syntax"}` | LAMBDA3 reports a syntax error. |
| Type error | `{"kind":"error","category":"type"}` | LAMBDA3 reports a type-checking error. |

Unknown keys inside `expected` cause a `400`. A timeout, transport failure, or
unexpected server error fails the case. The studio performs the comparison.

## Revisions and atomicity

Programs and collections start at revision `1`, with `created_at` and
`updated_at` set to the same UTC timestamp. Each successful PUT and each case
mutation updates the affected record's `updated_at` and advances its revision
by exactly one. Case writes advance the collection revision. Top-level
deletes check the current revision and remove the record.

The ETag is a single strong tag containing the quoted decimal revision, for
example `ETag: "3"`. Send the exact tag as `If-Match: "3"`. Weak tags,
wildcards, lists of tags, and other malformed values receive `400` for
existing targets. A missing or unowned program, collection, or target case receives
`404` before the precondition is evaluated. An existing target with a
missing header receives `428`, and a well-formed stale tag receives `409`.
Top-level `204` deletions have no ETag.

Revision checks and mutations are atomic. When two writers use the same
current revision, at most one succeeds. Failed writes leave the record,
its revision, and its case order unchanged. SQLite commits each successful write
before the service sends the response. Accounts, password verifiers, owner IDs,
records, revisions, timestamps, and ordered cases survive restart. An interrupted
transaction leaves either the complete prior or the complete new state.

The SQLite store uses the `DELETE` rollback journal with `synchronous=EXTRA`
and enables foreign keys on every connection. Write transactions acquire
the writer lock before reading data used for revision or capacity checks.
Schema initialization runs in a transaction and records version `1` in
`PRAGMA user_version`. Startup rejects a schema version it cannot read.
Use the documented commands to check the live store, take a backup while
the app is running, or restore with the app stopped. [Database backup and recovery](README.md#database-backup-and-recovery)

## Limits and pagination

| Limit | Value |
| --- | --- |
| Source | 16,384 UTF-8 bytes per program or case |
| Description | 2,048 Unicode characters |
| HTTP request body | 262,144 bytes |
| Page size | 1–50 items, default 50 |
| Cases per collection | 50 |
| Live records | 500 per account, counting programs, collections, and their cases |

An oversized source or description or an invalid page size receives `400`.
An oversized request body on a supported API method and route receives
`413`, including on routes that do not read a body. A create or append
that would exceed record capacity receives `409`.

An initial list request omits `cursor`. It captures the ordered record
representations as of that request, including case contents for collections.
Creation order is stable across updates. Later additions are excluded from
the chain, and later updates and deletes leave the captured values intact.

Pass the returned `next_cursor` to fetch the next page. Omit `limit` to use
the page size selected for the chain, or repeat that size. `next_cursor: null`
marks the end. Use only `limit` and `cursor`, each at most once. Unknown,
empty, or wrong-resource cursors and conflicting page sizes receive `400`.

An opaque cursor is bound to its account, resource type, snapshot, page size,
and offset. A snapshot expires ten minutes after capture. The service keeps
at most four snapshots per account and 16 across the process, evicting the
oldest snapshot in the applicable scope when a new capture exceeds a limit.
Any expired, evicted, wrong-account, or otherwise invalid cursor receives
the same `400 invalid_request`. Request the first page again to start a new
snapshot. Snapshots and cursors expire on restart.

## Errors

Every error response uses `{"error":{"code":"...","message":"..."}}`. A
revision conflict also contains `error.current_revision`. Code against
`error.code` and use `error.message` for display.

| HTTP status | Code | Condition |
| --- | --- | --- |
| `400` | `invalid_request` | Malformed JSON, invalid fields, or invalid parameters, including malformed `If-Match` |
| `400` | `password_policy` | A new password fails the length or blocklist policy. The message explains how to choose another. |
| `401` | `authentication_required` | Missing, invalid, expired, or revoked session |
| `401` | `invalid_credentials` | Sign-in failed, or the current password is incorrect |
| `403` | `csrf_failed` | Origin or CSRF validation failed |
| `404` | `record_not_found` | Unknown route, including doubled-slash paths, or missing or unowned program, collection, or case |
| `405` | `method_not_allowed` | Unsupported method on a known route. The response includes `Allow`. |
| `409` | `duplicate_name` | Name already exists in its scope |
| `409` | `revision_conflict` | Stale `If-Match` |
| `409` | `capacity_limit` | A write would exceed record or collection capacity |
| `413` | `request_too_large` | HTTP body exceeds the byte limit |
| `415` | `unsupported_media_type` | Required JSON media type is missing or unsupported |
| `428` | `precondition_required` | Required `If-Match` is missing on an existing target |
| `429` | `rate_limited` | Too many attempts from the client. `Retry-After` gives the remaining wait in seconds. |
| `500` | `internal_error` | Unexpected failure, with internal details kept out of the response |

## HTTP examples

Angle-bracket values below stand for runtime values or password placeholders.

### Bootstrap, register, and sign in

```http
GET /api/v1/auth/csrf
Origin: http://127.0.0.1:8001
```

```http
HTTP/1.1 200 OK
Content-Type: application/json
Cache-Control: no-store
Set-Cookie: lambda_csrf_context=<anonymous-context>; HttpOnly; SameSite=Lax; Path=/

{"csrf_token":"<anonymous-token>"}
```

```http
POST /api/v1/auth/register
Origin: http://127.0.0.1:8001
Cookie: lambda_csrf_context=<anonymous-context>
X-CSRF-Token: <anonymous-token>
Content-Type: application/json

{"username":"student","password":"<password>"}
```

```http
HTTP/1.1 202 Accepted
Content-Type: application/json

{"message":"If registration was accepted, you can now sign in."}
```

```http
POST /api/v1/auth/login
Origin: http://127.0.0.1:8001
Cookie: lambda_csrf_context=<anonymous-context>
X-CSRF-Token: <anonymous-token>
Content-Type: application/json

{"username":"student","password":"<password>"}
```

```http
HTTP/1.1 200 OK
Content-Type: application/json
Cache-Control: no-store
Set-Cookie: lambda_session=<session>; HttpOnly; SameSite=Lax; Path=/

{"csrf_token":"<session-token>"}
```

### Authenticated program creation

```http
POST /api/v1/programs
Origin: http://127.0.0.1:8001
Cookie: lambda_session=<session>
X-CSRF-Token: <session-token>
Content-Type: application/json

{"name":"Arithmetic","source":"6 * 7"}
```

```http
HTTP/1.1 201 Created
Content-Type: application/json
ETag: "1"

{"program":{"id":"9a5a8bfeaf8341b49b6f9341d7955320","name":"Arithmetic","source":"6 * 7","description":"","created_at":"2026-11-23T15:00:00Z","updated_at":"2026-11-23T15:00:00Z","revision":1}}
```

### Authentication, CSRF, and ownership errors

| Request | HTTP | JSON body |
| --- | --- | --- |
| `GET /api/v1/programs` with no session or an expired session | `401` | `{"error":{"code":"authentication_required","message":"Sign in to continue."}}` |
| `POST /api/v1/programs` with a valid session and missing CSRF header | `403` | `{"error":{"code":"csrf_failed","message":"Request could not be verified."}}` |
| `GET /api/v1/programs/<id>` with another account's valid session | `404` | `{"error":{"code":"record_not_found","message":"Program not found."}}` |

### Stale revision conflict

```http
PUT /api/v1/programs/9a5a8bfeaf8341b49b6f9341d7955320
Origin: http://127.0.0.1:8001
Cookie: lambda_session=<session>
X-CSRF-Token: <session-token>
Content-Type: application/json
If-Match: "1"

{"name":"Arithmetic","source":"21 * 2"}
```

```http
HTTP/1.1 409 Conflict
Content-Type: application/json

{"error":{"code":"revision_conflict","message":"If-Match does not match the current revision.","current_revision":2}}
```
