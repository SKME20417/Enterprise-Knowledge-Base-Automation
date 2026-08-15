/**
 * Cognito Authorization Code flow with PKCE.
 *
 * Tokens live in module scope — never in localStorage or a readable cookie
 * (FR-F7). Any XSS that can read storage can exfiltrate a token that outlives
 * the page; a token in a closure at least dies with the tab.
 *
 * A page reload therefore loses the token. That is deliberate: recovery is a
 * redirect to Cognito, which returns immediately without a prompt while the
 * user's Cognito session cookie is still valid.
 */

export type AuthConfig = {
  domain: string; // https://ekba-dev.auth.<region>.amazoncognito.com
  clientId: string;
  redirectUri: string;
  scopes?: string[];
};

type TokenSet = {
  accessToken: string;
  refreshToken?: string;
  expiresAt: number; // epoch ms
};

// Module scope, not storage. Cleared on reload by design.
let tokens: TokenSet | null = null;
let config: AuthConfig | null = null;

// The verifier and state must survive the redirect, so they go in
// sessionStorage. Neither is a credential: the verifier is single-use and
// worthless without the authorization code, and both are cleared on callback.
const VERIFIER_KEY = "ekba-pkce-verifier";
const STATE_KEY = "ekba-oauth-state";

const DEFAULT_SCOPES = ["openid", "email", "profile"];

export function configureAuth(next: AuthConfig): void {
  config = next;
}

function requireConfig(): AuthConfig {
  if (!config) throw new Error("configureAuth() must be called before use");
  return config;
}

function base64UrlEncode(bytes: ArrayBuffer): string {
  return btoa(String.fromCharCode(...new Uint8Array(bytes)))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

function randomString(byteLength = 32): string {
  const bytes = new Uint8Array(byteLength);
  crypto.getRandomValues(bytes);
  return base64UrlEncode(bytes.buffer);
}

async function challengeFor(verifier: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  return base64UrlEncode(digest);
}

/** Send the browser to Cognito to authenticate. */
export async function beginLogin(): Promise<void> {
  const cfg = requireConfig();
  const verifier = randomString();
  const state = randomString(16);

  sessionStorage.setItem(VERIFIER_KEY, verifier);
  sessionStorage.setItem(STATE_KEY, state);

  const params = new URLSearchParams({
    response_type: "code", // never "token": implicit puts credentials in the URL
    client_id: cfg.clientId,
    redirect_uri: cfg.redirectUri,
    scope: (cfg.scopes ?? DEFAULT_SCOPES).join(" "),
    state,
    code_challenge: await challengeFor(verifier),
    code_challenge_method: "S256",
  });

  window.location.assign(`${cfg.domain}/oauth2/authorize?${params}`);
}

/**
 * Handle the redirect back from Cognito.
 *
 * Returns false when there is no code in the URL, so it is safe to call on
 * every page load.
 */
export async function completeLogin(): Promise<boolean> {
  const cfg = requireConfig();
  const url = new URL(window.location.href);
  const code = url.searchParams.get("code");
  const returnedState = url.searchParams.get("state");
  if (!code) return false;

  const expectedState = sessionStorage.getItem(STATE_KEY);
  const verifier = sessionStorage.getItem(VERIFIER_KEY);
  sessionStorage.removeItem(STATE_KEY);
  sessionStorage.removeItem(VERIFIER_KEY);

  // Constant-ish comparison is unnecessary here (both values are ours and the
  // check is a CSRF guard, not a secret check), but the check itself is not
  // optional: without it an attacker can feed the app their own auth code.
  if (!expectedState || returnedState !== expectedState) {
    throw new Error("OAuth state mismatch — possible CSRF, login aborted");
  }
  if (!verifier) {
    throw new Error("Missing PKCE verifier — start the login again");
  }

  const response = await fetch(`${cfg.domain}/oauth2/token`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      grant_type: "authorization_code",
      client_id: cfg.clientId,
      code,
      redirect_uri: cfg.redirectUri,
      code_verifier: verifier,
    }),
  });

  if (!response.ok) {
    throw new Error(`Token exchange failed (${response.status})`);
  }

  const body = (await response.json()) as {
    access_token: string;
    refresh_token?: string;
    expires_in: number;
  };

  tokens = {
    accessToken: body.access_token,
    ...(body.refresh_token !== undefined ? { refreshToken: body.refresh_token } : {}),
    expiresAt: Date.now() + body.expires_in * 1000,
  };

  // Strip code and state from the address bar so they are not in history,
  // bookmarks, or a screenshot.
  url.searchParams.delete("code");
  url.searchParams.delete("state");
  window.history.replaceState({}, "", url.toString());

  return true;
}

/** Refresh slightly early, so a request never races the expiry. */
const REFRESH_MARGIN_MS = 60_000;

async function refresh(): Promise<void> {
  const cfg = requireConfig();
  if (!tokens?.refreshToken) {
    tokens = null;
    throw new Error("Session expired");
  }

  const response = await fetch(`${cfg.domain}/oauth2/token`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      grant_type: "refresh_token",
      client_id: cfg.clientId,
      refresh_token: tokens.refreshToken,
    }),
  });

  if (!response.ok) {
    tokens = null; // rotation means a failed refresh cannot be retried
    throw new Error("Session expired");
  }

  const body = (await response.json()) as {
    access_token: string;
    refresh_token?: string;
    expires_in: number;
  };
  tokens = {
    accessToken: body.access_token,
    // Cognito rotates refresh tokens; keep the new one when supplied.
    refreshToken: body.refresh_token ?? tokens.refreshToken,
    expiresAt: Date.now() + body.expires_in * 1000,
  };
}

export function isAuthenticated(): boolean {
  return tokens !== null && Date.now() < tokens.expiresAt;
}

export async function getAccessToken(): Promise<string | null> {
  if (!tokens) return null;
  if (Date.now() > tokens.expiresAt - REFRESH_MARGIN_MS) {
    await refresh();
  }
  return tokens?.accessToken ?? null;
}

export function logout(): void {
  const cfg = requireConfig();
  tokens = null;
  const params = new URLSearchParams({
    client_id: cfg.clientId,
    logout_uri: cfg.redirectUri,
  });
  window.location.assign(`${cfg.domain}/logout?${params}`);
}

/** `fetch` with the bearer token attached and a 401 clearing the session. */
export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const token = await getAccessToken();
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const response = await fetch(path, { ...init, headers });
  if (response.status === 401) {
    tokens = null;
  }
  return response;
}

/** Test seam. Never call from application code. */
export function __setTokensForTest(next: TokenSet | null): void {
  tokens = next;
}
