const BASE = "/api/v1/auth";
const EXPIRED = "Sign in to continue.";

let session = null;
let csrfToken = null;
const changes = new EventTarget();

export class AuthError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

async function authRequest(path, { method = "GET", fields, token } = {}) {
  const headers = { Accept: "application/json" };
  if (fields !== undefined) headers["Content-Type"] = "application/json";
  if (token) headers["X-CSRF-Token"] = token;
  let response;
  try {
    response = await fetch(BASE + path, {
      method, headers, credentials: "same-origin", cache: "no-store",
      body: fields === undefined ? undefined : JSON.stringify(fields),
    });
  } catch {
    throw new AuthError("network_error", "Could not reach the server. Check your connection and try again.");
  }
  if (response.status === 204) return null;
  const data = await response.json().catch(() => null);
  if (response.ok && data) return data;
  const delay = Number(response.headers.get("Retry-After"));
  if (response.status === 429 && Number.isInteger(delay) && delay > 0) {
    throw new AuthError("rate_limited", `Too many attempts. Try again in ${delay} seconds.`);
  }
  throw new AuthError(data?.error?.code ?? "invalid_response",
    data?.error?.message ?? "The account service returned an unexpected response.");
}

function readToken(data) {
  if (typeof data.csrf_token !== "string" || !/^[A-Za-z0-9_-]{43}$/.test(data.csrf_token)) {
    throw new AuthError("invalid_response", "The account service returned an invalid security token.");
  }
  return data.csrf_token;
}

async function resolveAccount() {
  const account = await authRequest("/me");
  if (typeof account.id !== "string" || !account.id || typeof account.username !== "string") {
    throw new AuthError("invalid_response", "The account service returned an invalid account.");
  }
  return Object.freeze(account);
}

export async function restoreSession() {
  try {
    session = await resolveAccount();
    return session;
  } catch (error) {
    if (error.code === "authentication_required") return null;
    throw error;
  }
}

export async function register(fields) {
  const token = readToken(await authRequest("/csrf"));
  return authRequest("/register", { method: "POST", fields, token });
}

export async function signIn(fields) {
  const token = readToken(await authRequest("/csrf"));
  const fresh = readToken(await authRequest("/login", { method: "POST", fields, token }));
  session = await resolveAccount();
  csrfToken = fresh;
  return session;
}

export function onSessionExpired(callback) {
  changes.addEventListener("expired", callback);
}

export function currentSession() {
  if (!session) throw new AuthError("authentication_required", EXPIRED);
  return session;
}

export function ensureSession(expected) {
  if (expected !== session) throw new AuthError("authentication_required", EXPIRED);
}

export function expireSession(expected) {
  if (session !== expected) return;
  session = null;
  csrfToken = null;
  changes.dispatchEvent(new Event("expired"));
}

export async function checkSession(expected) {
  ensureSession(expected);
  try {
    const account = await resolveAccount();
    if (account.id !== expected.id) throw new AuthError("authentication_required", EXPIRED);
    ensureSession(expected);
  } catch (error) {
    if (error.code === "authentication_required") expireSession(expected);
    throw error;
  }
}

export async function csrfForSession(expected) {
  ensureSession(expected);
  if (csrfToken) return csrfToken;
  // Another tab can replace the cookie. Verify the account around refresh
  // before allowing a new token to authorize a library mutation.
  await checkSession(expected);
  const token = readToken(await authRequest("/csrf"));
  await checkSession(expected);
  csrfToken = token;
  return token;
}

export function rejectCsrf(expected, token) {
  if (session === expected && csrfToken === token) csrfToken = null;
}

async function accountMutation(path, method, fields) {
  const expected = currentSession();
  const token = await csrfForSession(expected);
  try {
    const data = await authRequest(path, { method, fields, token });
    ensureSession(expected);
    return data;
  } catch (error) {
    if (error.code === "authentication_required") expireSession(expected);
    if (error.code === "csrf_failed") {
      rejectCsrf(expected, token);
      await checkSession(expected);
    }
    throw error;
  }
}

export async function signOut() {
  await accountMutation("/logout", "POST");
  session = null;
  csrfToken = null;
}

export async function changePassword(fields) {
  csrfToken = readToken(await accountMutation("/password", "PUT", fields));
}
