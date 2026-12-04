const SESSION_STORAGE_KEY = "audixa_session_token";

export function getApiBaseUrl() {
  const raw =
    (window.__AUDIXA_CONFIG__ && typeof window.__AUDIXA_CONFIG__.API_BASE_URL === "string"
      ? window.__AUDIXA_CONFIG__.API_BASE_URL
      : "") || "";
  return raw.trim().replace(/\/+$/, "");
}

export function apiUrl(path) {
  if (!path) return getApiBaseUrl() || "/";
  if (/^https?:\/\//i.test(path)) return path;
  const base = getApiBaseUrl();
  const normalized = path.startsWith("/") ? path : `/${path}`;
  return `${base}${normalized}`;
}

export function editorUrlFor(transcriptId) {
  return `/editor/${encodeURIComponent(transcriptId)}`;
}

export function getSessionToken() {
  try {
    return (localStorage.getItem(SESSION_STORAGE_KEY) || "").trim();
  } catch (_err) {
    return "";
  }
}

export function saveSessionToken(token) {
  if (!token || typeof token !== "string") return;
  try {
    localStorage.setItem(SESSION_STORAGE_KEY, token.trim());
  } catch (_err) {
    // Ignore storage restriction errors in strict privacy modes.
  }
}

let sessionPromise = null;
let serverMaxFileBytes = 100 * 1024 * 1024;

export function getMaxFileBytes() {
  return serverMaxFileBytes;
}

export async function ensureSession(forceRefresh = false) {
  const existing = getSessionToken();
  if (existing && !forceRefresh && sessionPromise === null && ensureSession._bootstrapped) {
    return existing;
  }
  if (sessionPromise && !forceRefresh) {
    return sessionPromise;
  }

  sessionPromise = (async () => {
    const headers = {};
    if (existing && !forceRefresh) {
      headers["X-Audixa-Session"] = existing;
    }
    const resp = await fetch(apiUrl("/api/session"), {
      method: "POST",
      headers,
    });
    if (!resp.ok) {
      throw new Error(`Session initialization failed (${resp.status})`);
    }
    const data = await resp.json();
    if (data && Number.isFinite(data.max_file_bytes) && data.max_file_bytes > 0) {
      serverMaxFileBytes = data.max_file_bytes;
    }
    ensureSession._bootstrapped = true;
    if (data && data.session_token) {
      saveSessionToken(data.session_token);
      return data.session_token;
    }
    return existing || "";
  })();

  try {
    return await sessionPromise;
  } finally {
    sessionPromise = null;
  }
}

export async function apiFetch(path, options = {}) {
  const token = await ensureSession().catch(() => getSessionToken());
  const headers = new Headers(options.headers || {});
  if (token && !headers.has("X-Audixa-Session")) {
    headers.set("X-Audixa-Session", token);
  }
  return fetch(apiUrl(path), {
    ...options,
    headers,
  });
}
