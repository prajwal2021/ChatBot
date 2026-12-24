"use client";
import { useCallback, useEffect, useRef, useState, type SetStateAction } from "react";

export const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8020";
export const BASE = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
const UNREACHABLE = "Cannot reach the SA Staffing server. Is the backend running on port 8020?";

export type Me = { id: number; name: string; email: string; role: "manager" | "sa"; phone: string | null };

/** Call the API with the login cookie. Signed out (401) → the login page, then back here. Other errors throw the API's message. */
export async function api<T = unknown>(path: string, opts: { method?: string; body?: unknown } = {}): Promise<T> {
  let r: Response;
  try {
    r = await fetch(API + path, {
      method: opts.method ?? (opts.body ? "POST" : "GET"),
      headers: { "Content-Type": "application/json" },
      body: opts.body ? JSON.stringify(opts.body) : undefined,
      cache: "no-store",
      credentials: "include", // send the login cookie to the API, which is on another port
    });
  } catch {
    throw new Error(UNREACHABLE);
  }
  // signed out or session expired: go to the login page (login and sign-up show their own errors)
  if (r.status === 401 && path !== "/api/login" && path !== "/api/signup") {
    const here = window.location.pathname.slice(BASE.length) + window.location.search; // the page to come back to
    window.location.assign(`${BASE}/login${here && here !== "/" && !here.startsWith("/login") ? `?next=${encodeURIComponent(here)}` : ""}`);
  }
  if (!r.ok) {
    let msg = `Request failed (${r.status})`;
    try {
      const j = await r.json();
      if (typeof j.detail === "string") msg = j.detail;
    } catch {}
    throw new Error(msg);
  }
  return r.json();
}

const LIVE_MS = 5000;

/** Fetch `path` on mount (skipped when null). `reload` fetches again, e.g. after a change.
 *  `live` also fetches every 5 seconds while the tab is visible, so other people's changes show up by themselves. */
export function useApi<T>(path: string | null, live = false) {
  const [data, show] = useState<T | undefined>();
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(!!path);
  const current = useRef(path);
  // requests are numbered, so an answer that was asked for before what's on screen never replaces it
  const asked = useRef(0);
  const shown = useRef(0);
  const setData = useCallback((d: SetStateAction<T | undefined>) => {
    shown.current = ++asked.current;
    show(d);
  }, []);
  const load = useCallback(async (quiet = false) => {
    if (!path) return;
    const n = ++asked.current;
    try {
      const d = await api<T>(path);
      if (current.current === path && n > shown.current) {
        shown.current = n;
        show(d);
        setError(null);
      }
    } catch (e) {
      if (current.current === path && !quiet) setError((e as Error).message); // quiet: keep the page, the next try is 5 s away
    } finally {
      if (current.current === path) setLoading(false);
    }
  }, [path]);
  useEffect(() => {
    current.current = path;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- load() only sets state after the request resolves
    load();
  }, [path, load]);
  useEffect(() => {
    if (!live) return;
    const refresh = () => { if (!document.hidden) load(true); };
    const timer = setInterval(refresh, LIVE_MS);
    document.addEventListener("visibilitychange", refresh); // back on this tab: catch up at once
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [live, load]);
  return { data, error, loading, reload: () => load(), setData };
}

/** Where to go after signing in: the `?next=` page only if it is inside this app (a crafted link can't send people elsewhere). */
export function nextPage(): string {
  const n = new URLSearchParams(window.location.search).get("next") ?? "";
  return /^\/[^/\\]/.test(n) && !n.startsWith("/login") ? n : "/";
}

export const homeFor = (role: Me["role"]) => (role === "manager" ? "/students" : "/my-shifts");
