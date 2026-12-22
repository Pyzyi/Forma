// Minimal typed API client. Same-origin only; the session lives in an HttpOnly cookie.

// The CSRF token is required on every API request (GET included). Browser
// cookies are not isolated by port, so another app on the same host could see
// the session cookie – but not this token: localStorage is scoped to the exact
// origin (scheme + host + port) and is never sent automatically.
const CSRF_KEY = "forma.csrf";
let csrfToken: string | null = localStorage.getItem(CSRF_KEY);
let onUnauthorized: (() => void) | null = null;

// Requests nobody asked for (automatic refresh of an open page) are marked, so
// they do not keep the session alive: an unattended tab still signs out.
const IDLE_AFTER_MS = 60_000;
let lastInput = Date.now();
for (const event of ["pointerdown", "keydown", "wheel", "touchmove"]) {
  window.addEventListener(event, () => (lastInput = Date.now()), { passive: true, capture: true });
}

export function setCsrf(token: string | null): void {
  csrfToken = token;
  if (token) localStorage.setItem(CSRF_KEY, token);
  else localStorage.removeItem(CSRF_KEY);
}

export function hasCsrf(): boolean {
  return csrfToken !== null;
}

export function setUnauthorizedHandler(fn: () => void): void {
  onUnauthorized = fn;
}

export class ApiError extends Error {
  status: number;
  fields: string[];
  constructor(status: number, message: string, fields: string[] = []) {
    super(message);
    this.status = status;
    this.fields = fields;
  }
}

function messageFrom(body: unknown, status: number): { message: string; fields: string[] } {
  if (body && typeof body === "object" && "detail" in body) {
    const { detail, fields: rawFields } = body as { detail: unknown; fields?: unknown };
    const fields = Array.isArray(rawFields) ? rawFields.map(String) : [];
    if (typeof detail === "string") return { message: detail, fields };
    if (detail && typeof detail === "object" && "message" in detail) {
      return { message: String((detail as { message: unknown }).message), fields };
    }
  }
  return { message: status >= 500 ? "Serverfehler. Bitte später erneut versuchen." : `Fehler (${status})`, fields: [] };
}

async function raw(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<Response> {
  const headers: Record<string, string> = { accept: "application/json" };
  const file = body instanceof Blob;
  if (body !== undefined) headers["content-type"] = file ? body.type : "application/json";
  if (csrfToken) headers["x-csrf-token"] = csrfToken;
  if (Date.now() - lastInput > IDLE_AFTER_MS) headers["x-background"] = "1";
  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers,
      body: body === undefined ? undefined : file ? body : JSON.stringify(body),
      credentials: "same-origin",
      cache: "no-store",
      redirect: "error",
      signal,
    });
  } catch {
    throw new ApiError(0, "Keine Verbindung zum Server.");
  }
  if (res.status === 401 && !path.startsWith("/api/auth/")) onUnauthorized?.();
  if (!res.ok) {
    let parsed: unknown = null;
    try {
      parsed = await res.json();
    } catch {
      /* not JSON */
    }
    const { message, fields } = messageFrom(parsed, res.status);
    throw new ApiError(res.status, message, fields);
  }
  return res;
}

export async function api<T>(method: "GET" | "POST" | "PUT" | "DELETE", path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const res = await raw(method, path, body, signal);
  return (await res.json()) as T;
}

export const get = <T>(path: string) => api<T>("GET", path);
export const post = <T>(path: string, body?: unknown, signal?: AbortSignal) => api<T>("POST", path, body ?? {}, signal);
export const put = <T>(path: string, body: unknown) => api<T>("PUT", path, body);
export const del = <T>(path: string) => api<T>("DELETE", path);

/** Saves the answer as a file: GET without a body, POST with one (e.g. data export). */
export async function download(path: string, body: unknown, fallbackName: string): Promise<void> {
  const res = await raw(body === undefined ? "GET" : "POST", path, body);
  const blob = await res.blob();
  const cd = res.headers.get("content-disposition") ?? "";
  const match = /filename="([A-Za-z0-9._-]+)"/.exec(cd);
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = match?.[1] ?? fallbackName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Streams NDJSON events from a POST endpoint. */
export async function stream(
  path: string,
  body: unknown,
  onEvent: (ev: { delta?: string; error?: string; done?: boolean }) => void,
  signal?: AbortSignal,
): Promise<void> {
  const headers: Record<string, string> = { "content-type": "application/json", accept: "application/x-ndjson" };
  if (csrfToken) headers["x-csrf-token"] = csrfToken;
  const res = await fetch(path, { method: "POST", headers, body: JSON.stringify(body), credentials: "same-origin", signal });
  if (!res.ok || !res.body) {
    let parsed: unknown = null;
    try {
      parsed = await res.json();
    } catch {
      /* ignore */
    }
    if (res.status === 401) onUnauthorized?.();
    throw new ApiError(res.status, messageFrom(parsed, res.status).message);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let idx: number;
    while ((idx = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, idx).trim();
      buffer = buffer.slice(idx + 1);
      if (!line) continue;
      try {
        onEvent(JSON.parse(line));
      } catch {
        /* skip malformed line */
      }
    }
  }
}
