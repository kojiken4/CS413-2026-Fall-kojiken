import { AuthError, changePassword, checkSession, onSessionExpired, register, restoreSession, signIn, signOut } from "./auth.js";
import { hasUnsavedEdits, refreshPrograms } from "./programs.js";
import { hasUnsavedCollectionEdits, refreshCollections } from "./collections.js";

const authPanel = document.querySelector("#auth-panel");
const authHeading = document.querySelector("#auth-heading");
const authMessage = document.querySelector("#auth-message");
const authError = document.querySelector("#auth-error");
const signinForm = document.querySelector("#signin-form");
const registerForm = document.querySelector("#register-form");
const switchToSignin = document.querySelector("#switch-to-signin");
const switchToRegister = document.querySelector("#switch-to-register");
const workspace = document.querySelector("#studio-workspace");
const nav = document.querySelector("#workspace-nav");
const accountName = document.querySelector("#account-name");
const accountStatus = document.querySelector("#account-status");
const accountError = document.querySelector("#account-error");
const signoutButton = document.querySelector("#signout");
const showPassword = document.querySelector("#show-password-form");
const passwordForm = document.querySelector("#password-form");

let owner = null;
let accountBusy = false;

function notice(node, value = "") {
  node.textContent = value;
  node.hidden = !value;
}

function setAccountBusy(busy) {
  accountBusy = busy;
  for (const form of [signinForm, registerForm, passwordForm]) {
    form.querySelector("fieldset").disabled = busy;
  }
  signoutButton.disabled = busy;
  showPassword.disabled = busy;
}

function dismissPasswordForm() {
  passwordForm.reset();
  passwordForm.hidden = true;
  showPassword.setAttribute("aria-expanded", "false");
}

function showAuth(view, message = "", { focus = true } = {}) {
  const signingIn = view === "signin";
  history.replaceState(null, "", signingIn ? "/signin" : "/register");
  workspace.hidden = true;
  nav.hidden = true;
  signinForm.hidden = !signingIn;
  registerForm.hidden = signingIn;
  switchToSignin.hidden = signingIn;
  switchToRegister.hidden = !signingIn;
  authPanel.hidden = false;
  authHeading.textContent = signingIn ? "Sign in" : "Create an account";
  if (signingIn && owner) signinForm.elements.username.value = owner.username;
  notice(authMessage, message);
  notice(authError);
  if (focus) (signingIn ? signinForm : registerForm).elements.username.focus();
}

function showWorkspace(account) {
  if (owner && account.id !== owner.id) {
    // Drop all old editor state and pending operations before showing another account.
    location.replace("/");
    return;
  }
  const initialLoad = owner === null;
  owner = account;
  if (location.pathname !== "/") history.replaceState(null, "", "/");
  signinForm.reset();
  registerForm.reset();
  authPanel.hidden = true;
  workspace.hidden = false;
  nav.hidden = false;
  accountName.textContent = `Signed in as ${account.username}`;
  if (initialLoad) {
    void refreshPrograms();
    void refreshCollections();
  }
}

function lockWorkspace() {
  dismissPasswordForm();
  notice(accountError);
  notice(accountStatus);
  showAuth("signin", "Your session ended. Sign in to the same account to resume this tab’s work. A different account opens an empty editor.");
}

async function withAccountAction(action, errorNode) {
  if (accountBusy) return;
  setAccountBusy(true);
  notice(errorNode);
  try {
    await action();
  } catch (error) {
    const target = workspace.hidden ? authError : errorNode;
    notice(target, error instanceof AuthError ? error.message : "The account operation failed.");
  } finally {
    setAccountBusy(false);
    // The visible form may have changed while all fields were disabled.
    if (!authPanel.hidden && !authPanel.contains(document.activeElement)) {
      const form = signinForm.hidden ? registerForm : signinForm;
      form.elements.username.focus();
    }
  }
}

function authFields(form) {
  return Object.fromEntries(new FormData(form));
}

onSessionExpired(lockWorkspace);

for (const link of [switchToSignin, switchToRegister]) {
  link.addEventListener("click", (event) => {
    event.preventDefault();
    if (accountBusy) return;
    signinForm.elements.password.value = "";
    registerForm.elements.password.value = "";
    showAuth(link.dataset.authView);
  });
}

signinForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const fields = authFields(signinForm);
  signinForm.elements.password.value = "";
  void withAccountAction(async () => showWorkspace(await signIn(fields)), authError);
});

registerForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const fields = authFields(registerForm);
  registerForm.elements.password.value = "";
  void withAccountAction(async () => {
    const response = await register(fields);
    signinForm.elements.username.value = fields.username.trim();
    showAuth("signin", response.message);
  }, authError);
});

signoutButton.addEventListener("click", () => {
  if ((hasUnsavedEdits() || hasUnsavedCollectionEdits()) &&
      !window.confirm("Sign out and discard the unsaved changes in this tab?")) return;
  void withAccountAction(async () => {
    await signOut();
    location.replace("/signin");
  }, accountError);
});

showPassword.addEventListener("click", () => {
  notice(accountStatus);
  notice(accountError);
  if (passwordForm.hidden) {
    passwordForm.hidden = false;
    showPassword.setAttribute("aria-expanded", "true");
    passwordForm.elements.current_password.focus();
  } else {
    dismissPasswordForm();
  }
});

passwordForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const fields = authFields(passwordForm);
  passwordForm.reset();
  void withAccountAction(async () => {
    await changePassword(fields);
    dismissPasswordForm();
    notice(accountStatus, "Password changed. Your other sessions were signed out.");
  }, accountError);
});

// Hide the previous owner's workspace before this document can enter back/forward cache.
window.addEventListener("pagehide", () => {
  workspace.hidden = true;
  nav.hidden = true;
});
window.addEventListener("pageshow", async (event) => {
  if (!event.persisted || !owner || !authPanel.hidden) return;
  try {
    await checkSession(owner);
    showWorkspace(owner);
  } catch {
    lockWorkspace();
  }
});

async function initialize() {
  const view = location.pathname === "/register" ? "register" : "signin";
  try {
    const account = await restoreSession();
    if (account) showWorkspace(account);
    else showAuth(view);
  } catch (error) {
    showAuth(view);
    notice(authError, error instanceof AuthError ? error.message : "Could not check your session.");
  }
}

void initialize();
