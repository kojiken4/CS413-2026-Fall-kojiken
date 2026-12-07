# Assignment 10 verification

## Observed results

On December 6, 2026, verification used a standalone copy of
`MySolution/` and a new virtual environment on macOS 27.2.1 (arm64).
The environment used Python 3.15.2, SQLite 3.53.4, Flask 3.1.3,
Werkzeug 3.1.9, argon2-cffi 25.1.0, Playwright 1.65.2, and installed
Chrome 158.0.8127.108.

| Check | Observed result |
| --- | --- |
| Install `requirements-dev.txt` and run `python -m pip check` | Installation succeeded and pip reported no broken requirements. |
| `python -B -m unittest discover -s tests -v` | 59 passed. Includes HTTP, SQLite, RPC, and crash/restore tests. |
| `ASSIGN09_BROWSER_CHANNEL=chrome python -B -m unittest discover -s tests/browser -v` | 17 passed in headless Chrome. The successful integrated demo used real registration, Argon2id sign-in, SQLite, and packaged LAMBDA3. |
| OpenAPI validation and route comparison | The validator accepted `openapi.yaml`. All 20 versioned REST operations and `POST /rpc` matched the Flask route map. The browser pages, a studio asset, and health were public, and each matched library operation returned `401` without a session. |
| Flask startup, restart, and restore on `127.0.0.1:8001` | The documented Flask entry point served the studio and returned `42` for `6 * 7` through `/rpc`. An online backup captured the first program. Both programs survived a clean restart and the old session was rejected. Offline restore recovered the first program from the snapshot, and the validation checks passed. |

The automated checks supported my manual audit of the source, tests, and
documentation before each checkpoint commit. I checked the changes against
Assign10 and confirmed each checkpoint was ready before committing.
[AI assistance and manual review](AI-TRANSCRIPT.md)

## Requirement coverage

| Assign10 check | Representative tests and observed evidence |
| --- | --- |
| 1. Registration, validation, password normalization, and password change | `test_username_validation_and_duplicate_registration_have_generic_acknowledgement` matched the acknowledgement for valid new and taken names. `test_password_lengths_blocklist_unicode_normalization_and_no_truncation` checked lengths 14, 15, 256, and 257, blocklisted choices, NFC equivalence, and password differences at the last code point. `test_password_change_revokes_all_old_sessions_and_keeps_one_new_session` verified that only the new password signs in after the change. [Auth API tests](tests/test_auth_api.py) |
| 2. Generic login failures and password verifier handling | `test_generic_credentials_malformed_verifier_and_supported_rehash` compared failure status and JSON for a wrong password, an unknown account, and a malformed verifier. It also verified an eligible older verifier was upgraded after successful authentication. [Auth API tests](tests/test_auth_api.py) |
| 3. Sessions, cookie flags, rotation, revocation, and restart | `test_cookie_flags_in_loopback_and_https_and_loopback_transport_only` checked the loopback and HTTPS cookie attributes. `test_session_rotation_logout_and_public_account_fields` and `test_session_idle_absolute_restart_and_malformed_cookie` checked rotation, server-side idle and absolute expiry, replay rejection, logout, and restart behavior. `test_password_change_blocks_a_login_that_verified_the_old_password` confirmed the overlapping old-password login could not issue a session. [Auth API tests](tests/test_auth_api.py) |
| 4. Invalid sessions and sensitive data | `test_every_library_route_rejects_missing_invalid_revoked_and_expired_sessions` checked all 13 library operations, including nested cases, and `HEAD`. `test_storage_failure_uses_a_redacted_json_error_and_never_issues_a_cookie` checked that passwords, verifiers, CSRF values, and session IDs were absent from injected-error responses and logs. `test_session_rotation_logout_and_public_account_fields` verified that `/auth/me` returned only account ID and username. [Library security tests](tests/test_library_security.py) · [Auth API tests](tests/test_auth_api.py) |
| 5. Origin and CSRF checks | `test_origin_and_csrf_checks_on_all_mutations` tested registration, sign-in, sign-out, and password change. `test_all_library_mutations_check_origin_and_csrf_before_repository_access` tested all nine library mutations, valid reads, and unchanged revisions after rejection. `test_browser_bootstraps_without_explicit_origin_and_uses_http_only_session` verified a same-origin browser GET without an `Origin` header and confirmed the session cookie was HttpOnly. [Auth API tests](tests/test_auth_api.py) · [Library security tests](tests/test_library_security.py) · [Browser transport test](tests/browser/test_auth_bootstrap.py) |
| 6. Authentication on every library route | `test_every_library_route_rejects_missing_invalid_revoked_and_expired_sessions` exercised each supported method and resource. `test_protected_write_authentication_precedes_body_validation` observed `401` without a valid session, `403` without CSRF, and `413` for an authorized oversized write. [Library security tests](tests/test_library_security.py) |
| 7. Cross-account ownership and cursors | `test_cross_account_records_and_nested_cases_are_indistinguishable_from_unknown_ids` compared the `404` status and response body for foreign and nonexistent IDs, including with missing or stale revision headers. `test_both_list_cursors_are_scoped_to_the_verified_account` checked both resource types. `test_owner_fields_cannot_override_the_session` tried owner fields in input. [Library security tests](tests/test_library_security.py) |
| 8. Assign09 REST behavior on SQLite | `test_validation_rejects_invalid_fields_and_accepts_exact_field_limits`, `test_case_mutations_keep_ids_and_order_and_advance_the_parent_revision`, and `test_account_capacity_counts_cases_and_collection_deletion_frees_them` checked validation, order, ETags, and capacity. `test_concurrent_updates_recheck_revision_at_write_time` verified exactly one same-ETag edit succeeded. `test_account_cursor_captures_old_case_contents_and_expires` and `test_case_failure_rolls_back_revision_and_all_case_rows` checked stable snapshots, expiry, and atomic rollback. [Program API tests](tests/test_program_api.py) · [Collection API tests](tests/test_collection_api.py) · [SQLite tests](tests/test_sqlite_store.py) |
| 9. Throttling and recovery | `test_client_limit_recovers_and_account_pacing_does_not_lock_out_other_clients` observed `429` at the client cap, successful sign-in from another client, and recovery when the window ended. `test_registration_and_password_change_are_rate_limited_independently` exercised both other actions. `test_signin_shows_the_retry_window_when_throttled` checked the studio message. [Auth API tests](tests/test_auth_api.py) · [Studio auth tests](tests/browser/test_studio_auth.py) |
| 10. Persistent data, interrupted commit, backup, and restore | `test_clean_restart_keeps_accounts_and_records_but_expires_sessions` verified accounts, records, and session behavior. `test_process_killed_before_commit_recovers_complete_prior_state` recovered revision 2 and one case. `test_process_killed_after_commit_recovers_complete_new_state` recovered revision 3 and both complete cases. Both passed schema, SQLite integrity, and foreign-key checks on reopen. `test_online_backup_restore_and_session_invalidation` verified that an in-flight write was excluded from the backup and that a restore reinstated the snapshot. `test_invalid_backups_and_sidecars_leave_live_file_untouched` rejected corrupt files, incompatible schemas, orphaned rows, and live sidecars. [Recovery tests](tests/test_recovery.py) |
| 11. Password-authenticated studio demonstration | `test_real_registration_signin_reload_and_collection_demo` registered and signed in through the real forms, saved and reloaded a program, and reported two passing cases using real LAMBDA3. `test_expired_session_preserves_program_and_case_drafts_for_same_account` triggered a real `401` and verified both drafts survived without an automatic save. `test_different_account_starts_with_empty_editors_after_expiry` and `test_cookie_replaced_in_another_tab_cannot_save_the_old_accounts_draft` verified account switching. [Studio auth tests](tests/browser/test_studio_auth.py) |
| LAMBDA3 limits and captured source | `test_real_language_errors_and_compile_targets` checked syntax and type errors and both compiler targets. `test_http_body_limit_and_media_type` and `test_source_limit_counts_utf8_bytes` tested exact byte limits. `test_edit_during_run_keeps_original_case_source_and_id_on_result` held a real reply until a new revision was saved and confirmed the displayed result still used the original case ID and source. [RPC tests](tests/test_rpc.py) · [Collection run tests](tests/browser/test_collection_run.py) |

## Test fixtures and limits

- Tests create temporary databases and isolated accounts with generated
  passwords. The studio editor regressions sign in through the public API as
  a setup fixture and then use the real browser storage adapter.
- Time-sensitive cases use a controlled clock. Storage failure tests inject
  errors, and the recovery tests pause a real subprocess at a transaction
  boundary before killing it. The RPC timeout test simulates a worker timeout
  to verify the error response. The successful studio demonstration uses
  real Argon2id verification and real LAMBDA3.
- Restart and crash checks exercise an application exit or termination.
  Power-loss testing, browser runs other than installed macOS Chrome, and
  external or production deployment were outside this verification. HTTPS
  cookie flags were checked in Flask's HTTP test client.

## Presentation evidence

The [slide deck with speaker notes](presentation/Assign10-presentation.pptx)
and [video presentation](presentation/Assign10-presentation.mp4) explain the
browser, recovery, and LAMBDA3 test results.

The focused verification run passed all 7 studio authentication browser
tests and all 5 recovery tests. For the closure example in the explanation,
the scanner and parser produced the documented tokens and AST. The real
RPC service returned type `sint` and formatted value `42`. The generated
Python and JavaScript programs each printed `42` when run locally.
[LAMBDA3 trace](EXPLANATION.md#lambda3-source-to-result-trace)

These commands reproduce the expiry and recovery checks with isolated
databases. The expiry test advances the server clock and triggers a real
HTTP `401`.

```sh
ASSIGN09_BROWSER_CHANNEL=chrome python -B -m unittest discover -s tests/browser -p test_studio_auth.py -k expired_session -v
python -B -m unittest discover -s tests -p test_recovery.py -v
```
