"""Check route access and record ownership at the authenticated HTTP boundary."""

from secrets import token_urlsafe
from unittest.mock import patch

from library_support import AUTH, ORIGIN, SESSION, LibraryApiTestCase
from studio_storage.auth import Authentication
from studio_storage.auth_state import IDLE_SECONDS

PROGRAMS = "/api/v1/programs"
COLLECTIONS = "/api/v1/collections"
PROGRAM_FIELDS = {"name": "Arithmetic", "source": "6 * 7"}
COLLECTION_FIELDS = {"name": "Arithmetic"}
CASE_FIELDS = {"name": "Product", "source": "6 * 7", "expected": {"kind": "value", "value": "42"}}


class LibrarySecurityTests(LibraryApiTestCase):
    def setUp(self):
        self.now = 100.0
        with patch("studio_storage.http.Authentication",
                   side_effect=lambda database: Authentication(database, clock=lambda: self.now)):
            super().setUp()
        self.other, self.other_token = self.start_session(username="Other", password=token_urlsafe(24), register=True)
        self.other_headers = {"Origin": ORIGIN, "X-CSRF-Token": self.other_token}

    def assert_error(self, response, status, code):
        self.assertEqual(response.status_code, status, response.get_data(as_text=True))
        self.assertEqual(response.json["error"]["code"], code)
        self.assertEqual(set(response.json["error"]), {"message", "code"})
        self.assertIsNone(response.headers.get("Location"))
        self.assertIsNone(response.headers.get("ETag"))

    def create_records(self):
        saved = self.client.post(PROGRAMS, json=PROGRAM_FIELDS)
        self.assertEqual(saved.status_code, 201)
        program = f"{PROGRAMS}/{saved.json['program']['id']}"
        saved = self.client.post(COLLECTIONS, json=COLLECTION_FIELDS)
        self.assertEqual(saved.status_code, 201)
        collection = f"{COLLECTIONS}/{saved.json['collection']['id']}"
        appended = self.client.post(f"{collection}/cases", json=CASE_FIELDS, headers={"If-Match": '"1"'})
        self.assertEqual(appended.status_code, 201)
        test_case = f"{collection}/cases/{appended.json['collection']['cases'][0]['id']}"
        return program, collection, test_case

    @staticmethod
    def mutations(program, collection, test_case):
        return (
            ("POST", PROGRAMS, PROGRAM_FIELDS, None),
            ("PUT", program, PROGRAM_FIELDS, '"1"'),
            ("DELETE", program, None, '"1"'),
            ("POST", COLLECTIONS, COLLECTION_FIELDS, None),
            ("PUT", collection, COLLECTION_FIELDS, '"2"'),
            ("DELETE", collection, None, '"2"'),
            ("POST", f"{collection}/cases", CASE_FIELDS, '"2"'),
            ("PUT", test_case, CASE_FIELDS, '"2"'),
            ("DELETE", test_case, None, '"2"'),
        )

    def test_every_library_route_rejects_missing_invalid_revoked_and_expired_sessions(self):
        program, collection, test_case = self.create_records()
        reads = [("GET", path) for path in (PROGRAMS, COLLECTIONS, program, collection)]
        writes = [(method, path) for method, path, _, _ in self.mutations(program, collection, test_case)]
        routes = reads + writes
        bound = {
            (method, rule.rule) for rule in self.app.url_map.iter_rules()
            if rule.endpoint.startswith("library.")
            for method in rule.methods - {"HEAD", "OPTIONS"}
        }
        self.assertEqual(len(bound), len(routes))
        anonymous = self.app.test_client()
        malformed = self.app.test_client()
        malformed.set_cookie(SESSION, "not-a-session")
        revoked, token = self.start_session()
        revoked_value = revoked.get_cookie(SESSION).value
        self.assertEqual(revoked.post(
            f"{AUTH}/logout", headers={"Origin": ORIGIN, "X-CSRF-Token": token},
        ).status_code, 204)
        revoked.set_cookie(SESSION, revoked_value)
        expired, _ = self.start_session()
        self.now += IDLE_SECONDS

        for reason, client in (("missing", anonymous), ("malformed", malformed),
                               ("revoked", revoked), ("expired", expired)):
            for method, path in routes:
                with self.subTest(reason=reason, method=method, path=path):
                    self.assert_error(client.open(path, method=method), 401, "authentication_required")
            self.assertEqual(client.head(program).status_code, 401)

        self.assertEqual(anonymous.get("/api/v1/health").status_code, 200)

    def test_protected_write_authentication_precedes_body_validation(self):
        oversized = b" " * 262_145
        for client, headers, status, code in (
            (self.app.test_client(), {}, 401, "authentication_required"),
            (self.other, {"Origin": ORIGIN}, 403, "csrf_failed"),
            (self.other, self.other_headers, 413, "request_too_large"),
        ):
            with self.subTest(status=status):
                response = client.post(PROGRAMS, data=oversized, content_type="application/json", headers=headers)
                self.assert_error(response, status, code)

    def test_all_library_mutations_check_origin_and_csrf_before_repository_access(self):
        program, collection, test_case = self.create_records()
        original_program = self.client.get(program)
        original_collection = self.client.get(collection)
        member, token = self.start_session()
        for method, path, payload, etag in self.mutations(program, collection, test_case):
            for proof in (
                {"Origin": ORIGIN},
                {"Origin": ORIGIN, "X-CSRF-Token": self.other_token},
                {"Origin": ORIGIN, "X-CSRF-Token": "invalid"},
                {"X-CSRF-Token": token},
                {"Origin": "http://127.0.0.1", "X-CSRF-Token": token},
            ):
                headers = proof if etag is None else proof | {"If-Match": etag}
                with self.subTest(method=method, path=path, origin=proof.get("Origin")):
                    with patch("studio_storage.http.SQLiteDatabase.library", side_effect=AssertionError):
                        response = member.open(path, method=method, json=payload, headers=headers)
                    self.assert_error(response, 403, "csrf_failed")

        for path, original in ((program, original_program), (collection, original_collection)):
            read = member.get(path)
            self.assertEqual(read.status_code, 200)
            self.assertEqual(read.json, original.json)
            self.assertEqual(read.headers["ETag"], original.headers["ETag"])
            self.assertEqual(read.headers["Cache-Control"], "no-store")
        self.assertEqual(member.head(program).status_code, 200)
        self.assertEqual(len(member.get(PROGRAMS).json["items"]), 1)
        self.assertEqual(len(member.get(COLLECTIONS).json["items"]), 1)

    def test_cross_account_records_and_nested_cases_are_indistinguishable_from_unknown_ids(self):
        program, collection, test_case = self.create_records()
        missing_program = f"{PROGRAMS}/unknown"
        missing_collection = f"{COLLECTIONS}/unknown"
        missing_case = f"{missing_collection}/cases/unknown"
        both = (
            ("GET", program, missing_program),
            ("PUT", program, missing_program),
            ("DELETE", program, missing_program),
            ("GET", collection, missing_collection),
            ("PUT", collection, missing_collection),
            ("DELETE", collection, missing_collection),
            ("POST", f"{collection}/cases", f"{missing_collection}/cases"),
            ("PUT", test_case, missing_case),
            ("DELETE", test_case, missing_case),
        )
        for method, foreign, missing in both:
            for tag in ({}, {"If-Match": '"99"'}, {"If-Match": "malformed"}):
                with self.subTest(method=method, foreign=foreign, tag=tag):
                    headers = self.other_headers | tag
                    guess = self.other.open(foreign, method=method, headers=headers)
                    absent = self.other.open(missing, method=method, headers=headers)
                    self.assert_error(guess, 404, "record_not_found")
                    self.assertEqual(guess.get_data(), absent.get_data())

        self.assertEqual(self.other.get(PROGRAMS).json, {"items": [], "next_cursor": None})
        self.assertEqual(self.other.get(COLLECTIONS).json, {"items": [], "next_cursor": None})
        self.assertEqual(self.other.post(PROGRAMS, json=PROGRAM_FIELDS, headers=self.other_headers).status_code, 201)
        their_collection = self.other.post(COLLECTIONS, json=COLLECTION_FIELDS, headers=self.other_headers)
        self.assertEqual(their_collection.status_code, 201)
        their_path = f"{COLLECTIONS}/{their_collection.json['collection']['id']}"
        guessed_case = self.other.delete(f"{their_path}/cases/{test_case.rsplit('/', 1)[1]}", headers=self.other_headers)
        missing_case = self.other.delete(f"{their_path}/cases/unknown", headers=self.other_headers)
        self.assert_error(guessed_case, 404, "record_not_found")
        self.assertEqual(guessed_case.json, missing_case.json)
        self.assertEqual(self.client.get(program).headers["ETag"], '"1"')
        self.assertEqual(self.client.get(collection).headers["ETag"], '"2"')

    def test_owner_fields_cannot_override_the_session(self):
        program, _, _ = self.create_records()
        owner_id = self.client.get(f"{AUTH}/me").json["id"]
        for path, fields in ((PROGRAMS, PROGRAM_FIELDS), (COLLECTIONS, COLLECTION_FIELDS)):
            spoof = self.other.post(path, json=fields | {"owner_id": owner_id}, headers=self.other_headers)
            self.assert_error(spoof, 400, "invalid_request")
            self.assert_error(self.other.get(path, query_string={"owner_id": owner_id}), 400, "invalid_request")
        self.assert_error(self.other.get(program, query_string={"owner_id": owner_id}), 404, "record_not_found")

    def test_both_list_cursors_are_scoped_to_the_verified_account(self):
        for path, fields in ((PROGRAMS, PROGRAM_FIELDS), (COLLECTIONS, COLLECTION_FIELDS)):
            for name in ("First", "Second"):
                self.assertEqual(self.client.post(path, json=fields | {"name": name}).status_code, 201)
            first = self.client.get(path, query_string={"limit": 1}).json
            token = first["next_cursor"]
            self.assertTrue(token)
            foreign = self.other.get(path, query_string={"cursor": token})
            unknown = self.other.get(path, query_string={"cursor": "unknown"})
            self.assert_error(foreign, 400, "invalid_request")
            self.assertEqual(foreign.json, unknown.json)
            same_account, _ = self.start_session()
            next_page = same_account.get(path, query_string={"cursor": token}).json
            self.assertEqual([item["name"] for item in next_page["items"]], ["Second"])
