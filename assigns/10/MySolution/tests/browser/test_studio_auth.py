"""Drive the real studio forms, protected library, and packaged LAMBDA3."""

from secrets import token_urlsafe
from unittest.mock import patch

from playwright.sync_api import expect

from browser_support import StudioBrowserTestCase
from studio_storage.auth import Authentication
from studio_storage.auth_state import CSRF_SECONDS, IDLE_SECONDS


class StudioAuthTests(StudioBrowserTestCase):
    def make_app(self):
        self.now = 10.0
        # Advance only the server's clock. Credentials, cookies and RPC are real.
        with patch("studio_storage.http.Authentication",
                   side_effect=lambda db: Authentication(db, clock=lambda: self.now)):
            return super().make_app()

    def register_from_form(self, page, username, password):
        expect(page.get_by_role("heading", name="Create an account")).to_be_visible()
        page.locator("#register-form").get_by_label("Username").fill(username)
        page.locator("#register-form").get_by_label("Password", exact=True).fill(password)
        page.get_by_role("button", name="Create account", exact=True).click()
        expect(page.get_by_text("If registration was accepted, you can now sign in.")).to_be_visible()

    def sign_in_from_form(self, page, username, password):
        page.locator("#signin-form").get_by_label("Username").fill(username)
        page.locator("#signin-form").get_by_label("Password", exact=True).fill(password)
        page.get_by_role("button", name="Sign in", exact=True).click()
        expect(page.get_by_text(f"Signed in as {username}", exact=True)).to_be_visible()
        expect(page).to_have_url(self.url + "/")

    def save_program(self, page, name="Arithmetic", source="6 * 7"):
        page.get_by_label("Name", exact=True).fill(name)
        page.get_by_label("LAMBDA source").fill(source)
        page.get_by_role("button", name="Save program").click()
        expect(page.locator("#save-status")).to_have_text("Saved · revision 1")

    def add_case(self, page, name, source, outcome, revision, value=None):
        page.get_by_role("button", name="Add case", exact=True).click()
        page.get_by_label("Case name").fill(name)
        page.get_by_label("Case source").fill(source)
        page.get_by_label("Expected outcome").select_option(outcome)
        if value is not None:
            page.get_by_label("Expected value").fill(value)
        page.get_by_role("button", name="Save case").click()
        expect(page.locator("#collection-status")).to_have_text(f"Saved · revision {revision}")

    def test_real_registration_signin_reload_and_collection_demo(self):
        page = self.page_in_new_context()
        page.goto(self.url + "/register")
        expect(page.locator("#studio-workspace")).to_be_hidden()
        self.register_from_form(page, "Alice", self.credentials["password"])
        self.sign_in_from_form(page, "Alice", self.credentials["password"])
        self.save_program(page)
        self.assertEqual(page.evaluate("document.cookie"), "")
        self.assertEqual(page.evaluate("[localStorage.length, sessionStorage.length]"), [0, 0])

        page.reload()
        page.get_by_role("button", name="Arithmetic", exact=True).click()
        expect(page.get_by_label("LAMBDA source")).to_have_value("6 * 7")

        page.get_by_label("Collection name").fill("Examples")
        page.get_by_role("button", name="Create collection").click()
        expect(page.locator("#collection-status")).to_have_text("Saved · revision 1")
        self.add_case(page, "Value", "6 * 7", "value", 2, "42")
        self.add_case(page, "Type check", "1 + true", "type", 3)

        collection = page.request.get(self.url + "/api/v1/collections").json()["items"][0]
        page.get_by_role("button", name="Run collection", exact=True).click()
        expect(page.locator("#run-status")).to_have_text("2 passed, 0 failed.")
        for saved, label in zip(collection["cases"], ("Value", "Type check"), strict=True):
            result = page.get_by_role("list", name="Case results").locator(f'[data-case-id="{saved["id"]}"]')
            result.get_by_text(f"Pass · {label}").click()
            expect(result.locator("pre")).to_have_text(saved["source"])

    def test_expired_session_preserves_program_and_case_drafts_for_same_account(self):
        page = self.authenticated_page()
        page.goto(self.url)
        self.save_program(page)
        page.get_by_label("Collection name").fill("Examples")
        page.get_by_role("button", name="Create collection").click()
        expect(page.locator("#collection-status")).to_have_text("Saved · revision 1")
        self.add_case(page, "Value", "6 * 7", "value", 2, "42")
        page.get_by_label("Case source").fill("40 + 2")
        page.get_by_label("LAMBDA source").fill("21 * 2")
        self.now += IDLE_SECONDS
        with page.expect_response(lambda response: response.request.method == "PUT" and response.status == 401):
            page.get_by_role("button", name="Save program").click()
        expect(page.get_by_text("Your session ended.", exact=False)).to_be_visible()
        expect(page.locator("#studio-workspace")).to_be_hidden()
        self.sign_in_from_form(page, self.credentials["username"], self.credentials["password"])
        expect(page.get_by_label("LAMBDA source")).to_have_value("21 * 2")
        expect(page.get_by_label("Case source")).to_have_value("40 + 2")
        expect(page.locator("#save-status")).to_have_text("Unsaved changes")
        expect(page.locator("#collection-status")).to_have_text("Unsaved case changes")
        saved = page.request.get(self.url + "/api/v1/programs").json()["items"][0]
        self.assertEqual((saved["source"], saved["revision"]), ("6 * 7", 1))
        page.get_by_role("button", name="Save program").click()
        expect(page.locator("#save-status")).to_have_text("Saved · revision 2")
        page.get_by_role("button", name="Save case").click()
        expect(page.locator("#collection-status")).to_have_text("Saved · revision 3")

    def test_different_account_starts_with_empty_editors_after_expiry(self):
        page = self.authenticated_page()
        page.goto(self.url)
        self.save_program(page, "Private program")
        page.get_by_label("LAMBDA source").fill("private draft")
        self.now += IDLE_SECONDS
        page.get_by_role("button", name="Save program").click()
        expect(page.get_by_role("heading", name="Sign in", exact=True)).to_be_visible()
        page.get_by_role("link", name="Create an account").click()
        password = token_urlsafe(24)
        self.register_from_form(page, "Other", password)
        self.sign_in_from_form(page, "Other", password)
        expect(page.get_by_label("Name", exact=True)).to_have_value("")
        expect(page.get_by_label("LAMBDA source")).to_have_value("")
        expect(page.get_by_text("No programs saved yet.")).to_be_visible()
        self.assertEqual(page.request.get(self.url + "/api/v1/programs").json()["items"], [])

    def test_change_password_sign_out_sign_in_and_delete_saved_program(self):
        page = self.authenticated_page()
        page.goto(self.url)
        self.save_program(page)
        page.get_by_role("button", name="Change password").click()
        page.get_by_label("Current password").fill(self.credentials["password"])
        replacement = token_urlsafe(24)
        page.get_by_label("New password").fill(replacement)
        page.get_by_role("button", name="Save password").click()
        expect(page.get_by_text("Password changed.", exact=False)).to_be_visible()
        page.get_by_role("button", name="Sign out", exact=True).click()
        expect(page.get_by_role("heading", name="Sign in", exact=True)).to_be_visible()
        page.locator("#signin-form").get_by_label("Username").fill(self.credentials["username"])
        page.locator("#signin-form").get_by_label("Password", exact=True).fill(self.credentials["password"])
        page.get_by_role("button", name="Sign in", exact=True).click()
        expect(page.get_by_role("alert")).to_have_text("Credentials could not be verified.")
        self.sign_in_from_form(page, self.credentials["username"], replacement)
        page.get_by_role("button", name="Arithmetic", exact=True).click()
        expect(page.locator("#save-status")).to_have_text("Saved · revision 1")
        page.once("dialog", lambda dialog: dialog.accept())
        page.get_by_role("button", name="Delete program", exact=True).click()
        expect(page.get_by_text("No programs saved yet.")).to_be_visible()
        expect(page.locator("#save-status")).to_have_text("New program")

    def test_expired_csrf_keeps_draft_and_requires_an_explicit_retry(self):
        page = self.authenticated_page()
        page.goto(self.url)
        self.save_program(page)
        self.now += CSRF_SECONDS
        page.get_by_label("LAMBDA source").fill("40 + 2")
        page.get_by_role("button", name="Save program").click()
        expect(page.get_by_role("alert")).to_have_text("The request could not be verified. Try again.")
        expect(page.get_by_label("LAMBDA source")).to_have_value("40 + 2")
        self.assertEqual(page.request.get(self.url + "/api/v1/programs").json()["items"][0]["revision"], 1)
        page.get_by_role("button", name="Save program").click()
        expect(page.locator("#save-status")).to_have_text("Saved · revision 2")

    def test_cookie_replaced_in_another_tab_cannot_save_the_old_accounts_draft(self):
        page = self.authenticated_page()
        page.goto(self.url)
        self.save_program(page)
        # This unsaved new program would be writable by either account if the
        # storage adapter silently refreshed the token against the new cookie.
        page.get_by_role("button", name="New program").click()
        page.get_by_label("Name", exact=True).fill("Private draft")
        page.get_by_label("LAMBDA source").fill("private text")
        other_tab = page.context.new_page()
        headers = self.csrf_headers(other_tab)
        account = {"username": "Other", "password": token_urlsafe(24)}
        auth = self.url + "/api/v1/auth"
        self.assertEqual(other_tab.request.post(auth + "/register", data=account, headers=headers).status, 202)
        self.assertEqual(other_tab.request.post(auth + "/login", data=account, headers=headers).status, 200)
        page.get_by_role("button", name="Save program").click()
        expect(page.get_by_role("heading", name="Sign in", exact=True)).to_be_visible()
        expect(page.get_by_text("Your session ended.", exact=False)).to_be_visible()
        expect(page.locator("#studio-workspace")).to_be_hidden()
        self.assertEqual(other_tab.request.get(self.url + "/api/v1/programs").json()["items"], [])
        self.sign_in_from_form(page, account["username"], account["password"])
        expect(page.get_by_label("LAMBDA source")).to_have_value("")

    def test_signin_shows_the_retry_window_when_throttled(self):
        page = self.page_in_new_context()
        page.goto(self.url + "/signin")
        signin = page.locator("#signin-form")
        signin.get_by_label("Username").fill("Unknown")
        with patch("studio_storage.auth_state.CLIENT_ATTEMPTS", 1):
            signin.get_by_label("Password", exact=True).fill(self.credentials["password"])
            signin.get_by_role("button", name="Sign in", exact=True).click()
            expect(page.get_by_role("alert")).to_have_text("Credentials could not be verified.")
            signin.get_by_label("Password", exact=True).fill(self.credentials["password"])
            signin.get_by_role("button", name="Sign in", exact=True).click()
            expect(page.get_by_role("alert")).to_have_text("Too many attempts. Try again in 60 seconds.")
