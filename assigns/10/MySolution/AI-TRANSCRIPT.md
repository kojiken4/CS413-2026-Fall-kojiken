# AI assistance transcript

## AI use and manual review

I used OpenAI Codex in the Codex desktop app to review Assign10, plan the
work, and help implement and test password-authenticated LAMBDA-studio.
Before making each checkpoint commit, I manually reviewed and audited all
changes for that milestone, including the source code, tests, and
documentation. I checked the changes against Assign10 and confirmed they
were ready before committing. I made the commits myself and told Codex
when to move on to the next step.

## Important prompts and suggestions

- I asked Codex to explain the assignment and divide the work into steps I
  could review and commit separately.
- I asked it to stay within the required local submission, explain each
  step before editing, and pause with a suggested commit message afterward.

## Implementation and testing

| Checkpoint | AI assistance |
| --- | --- |
| Assign09 baseline | Identified the starter files, imported the studio and packaged Assign07 runtime, and ran the existing suites. |
| REST and RPC contracts | Drafted the authentication, CSRF, ownership, and durability contracts and validated the OpenAPI document. |
| Same-origin RPC | Mounted the existing Assign07 dispatcher on `/rpc`, removed the relay, and tested real LAMBDA3 results and request limits. |
| SQLite storage | Implemented schema initialization, owner-scoped transactions, and bounded cursor snapshots. Tested rollback and concurrent revision checks. |
| Authentication | Implemented Argon2id verification, session rotation and expiry, CSRF bootstrap, rate limits, and password change. Measured the selected work factor and tested revocation during concurrent sign-in. |
| Library integration | Connected the session-derived account ID to every program, collection, and case route and tested both account isolation and conditional saves. |
| Studio account workflows | Added the account forms and adapters, preserved same-account drafts through reauthentication, and exercised the real browser-to-LAMBDA3 flow. |
| Backup and recovery | Added the recovery commands and tested online backup, restore validation, clean restart, and process termination before and after commit. |
| Submission verification | Checked a standalone copy, compared the running routes with the API contract, and recorded setup and test results. |
| Final report and presentation | Helped draft the project explanation and slides, revise the speaker notes, review my recording, and convert the video's embedded audio from AAC to MP3. |

The work started from my existing Assign09 studio and packaged Assign07
language implementation. My audit covered the REST and RPC contracts,
password and session handling, per-account access to records and cursors,
the studio workflows, and the SQLite backup and recovery changes.

The automated checks supported my manual review. The standalone run
passed 59 automated tests and 17 browser tests. [Test coverage and observed results](TESTING.md)

The test suite identifies where it uses a
controlled clock, injected failure, or simulated transport outcome.
The successful end-to-end flow uses real password verification and the
packaged LAMBDA3 interpreter.
