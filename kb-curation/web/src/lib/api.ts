"use client";
import { useCallback, useEffect, useRef, useState } from "react";

export const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8010";
export const MUST_CHANGE = "Choose a new password first.";   // users.current_user's answer until they do

export async function api<T = unknown>(path: string, opts: { method?: string; body?: unknown } = {}): Promise<T> {
  const r = await fetch(API + path, {
    method: opts.method ?? (opts.body ? "POST" : "GET"),
    headers: { "Content-Type": "application/json" },
    body: opts.body ? JSON.stringify(opts.body) : undefined,
    cache: "no-store",
    credentials: "include", // send the login cookie to the API, which may be on another port
  });
  // signed out or session expired: go to the login page (login itself shows its own error)
  if (r.status === 401 && path !== "/api/login") {
    const base = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
    const here = window.location.pathname.slice(base.length) + window.location.search;   // the page to come back to after signing in
    window.location.assign(`${base}/login${here && here !== "/" && !here.startsWith("/login") ? `?next=${encodeURIComponent(here)}` : ""}`);
  }
  if (!r.ok) {
    let msg = `Request failed (${r.status})`;
    try {
      const j = await r.json();
      if (typeof j.detail === "string") msg = j.detail;
    } catch {}
    // a password an admin set: Settings first, then back here (the API refuses everything else until then)
    if (r.status === 403 && msg === MUST_CHANGE) {
      const base = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
      const here = window.location.pathname.slice(base.length) + window.location.search;
      if (!here.startsWith("/settings") && !/^\/[^/]+\/settings/.test(here))
        window.location.assign(`${base}/settings?next=${encodeURIComponent(here || "/")}`);
    }
    throw new Error(msg);
  }
  return r.json();
}

/** A request that never got an answer (offline, VPN dropped, laptop asleep, connection reset), as each browser says it. */
export function isNetworkError(e: unknown): boolean {
  return e instanceof TypeError && /failed to fetch|load failed|networkerror|network error/i.test(e.message);
}

export const OFFLINE_MESSAGE = API.includes("localhost")
  ? "Cannot reach the KB Curation server. Is the backend running on port 8010?"
  : "Can't reach the KB Curation server right now. Check that you're on the TTU network or VPN; this page keeps trying.";

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const RETRIES = [1000, 3000];        // a dropped request is asked again after 1 s, then 3 s, before it counts as failed
const SHOW_AFTER = 2;                // with something already on screen, a connection problem shows after this many failed loads

/** Fetch `path` (skipped when null). `refresh` re-fetches every N ms without flashing the loading state.
 *  A refresh is skipped while the last one is still running or the tab is hidden, and runs at once when the tab comes
 *  back or the connection returns. A brief network drop is retried and, while there is data on screen, not shown. */
export function useApi<T>(path: string | null, refresh?: number) {
  const [data, setData] = useState<T | undefined>();
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(!!path);
  const current = useRef(path);
  const busy = useRef(false);
  const hasData = useRef(false);
  const dropped = useRef(0);
  const load = useCallback(async () => {
    if (!path) return;
    busy.current = true;
    try {
      let d: T | undefined;
      for (let attempt = 0; ; attempt++) {
        try {
          d = await api<T>(path);
          break;
        } catch (e) {
          if (!isNetworkError(e) || attempt >= RETRIES.length || current.current !== path) throw e;
          await sleep(RETRIES[attempt]);
        }
      }
      if (current.current === path) {
        setData(d);
        setError(null);
        hasData.current = true;
        dropped.current = 0;
      }
    } catch (e) {
      if (current.current !== path) return;
      if (isNetworkError(e)) {
        dropped.current += 1;
        if (!hasData.current || dropped.current >= SHOW_AFTER) setError(OFFLINE_MESSAGE);
      } else {
        setError(e instanceof Error ? e.message : String(e));
      }
    } finally {
      busy.current = false;
      if (current.current === path) setLoading(false);
    }
  }, [path]);
  useEffect(() => {
    current.current = path;
    hasData.current = false;
    dropped.current = 0;
    if (!path) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- reset when the request is switched off
      setData(undefined);
      setLoading(false);
      return;
    }
    setLoading(true);
    load();
    if (!refresh) return;
    const tick = () => {
      if (!busy.current && !document.hidden) load();
    };
    const t = setInterval(tick, refresh);
    const back = () => {
      if (!document.hidden) tick();
    };
    document.addEventListener("visibilitychange", back);
    window.addEventListener("online", tick);
    return () => {
      clearInterval(t);
      document.removeEventListener("visibilitychange", back);
      window.removeEventListener("online", tick);
    };
  }, [path, refresh, load]);
  return { data, error, loading, reload: load, setData };
}

// ── types ────────────────────────────────────────────────────────────────────
export type DiffLine = { t: "+" | "-" | " " | "@"; s: string };
export type Run = {
  id: number; status: "queued" | "running" | "done" | "failed"; stage: string; trigger: string;
  progress: { fetched?: number; found?: number; current?: string; applied?: number };
  stats: Record<string, number>; error: string | null; created_by: string; created_at: string; started_at: string | null; finished_at: string | null;
};
export type Category = { id: number; key: string; name: string; description: string; keywords: string[]; color: string; position: number; total: number; waiting: number; also: number };
export type PageRef = { id: number; url: string; title: string; status?: string };
export type EntryStatus = "new" | "changed" | "removal" | "approved" | "rejected" | "removed";
export type Entry = {
  id: number; status: EntryStatus; title: string; excerpt?: string; content?: string; category_id: number | null; secondary_ids: number[]; labels: string[];
  page: PageRef | null; has_approved: boolean; duplicate_of: number | null; manual_edit: boolean; edited: boolean; reviewer: string | null;
  reviewed_at: string | null; detected_at: string; updated_at: string; revision: number;
  scope: { in: boolean; topic_id: number | null; score: number | null; topic: string | null } | null;
};
export type EntryDetail = Entry & {
  content: string; approved: { title: string; content: string; category_id: number | null; secondary_ids: number[]; labels: string[] } | null;
  diff?: DiffLine[]; added?: number; removed?: number;
  comments: { id: number; author: string; body: string; created_at: string }[];
  history: { id: number; action: string; actor: string; detail: Record<string, unknown>; created_at: string }[];
};
export type PageRow = {
  id: number; url: string; title: string; status: "active" | "removed" | "skipped" | "error" | "excluded"; reason: string | null; http_status: number | null; depth: number; found_via: "link" | "sitemap" | "manual"; verdict: "ok" | "fail" | null; kept_by_person: boolean;
  first_seen_at: string; last_crawled_at: string | null; last_changed_at: string | null; last_change_kind: string | null; change_count: number;
  changed_in_last_run: boolean; new_in_last_run: boolean; entries: number; waiting: number;
};
export type PageEvent = { id: number; kind: "new" | "changed" | "removed" | "restored"; added: number; removed: number; created_at: string; run_id: number; page: PageRef; diff?: DiffLine[] };
export type Change = { entry_id: number; change: "added" | "modified" | "removed"; title: string; category: string; source_url: string | null; diff: DiffLine[]; added: number; removed: number; meta: string[] };
export type Item = { entry_id: number; title: string; content: string; category_id: number | null; category: string; color: string; secondary: string[]; labels: string[]; source_url: string | null; source_title: string | null; manual_edit: boolean };
export type Version = { id: number; number: number; note: string; created_by: string; created_at: string; stats: { added?: number; modified?: number; removed?: number; total?: number }; items?: Item[]; changes?: Change[]; categories?: Category[] };
export type Overview = {
  chatbot: { key: string; name: string; description: string };
  pages: { active: number; removed: number; skipped: number; error: number };
  entries: Record<EntryStatus, number>; waiting: number; live: number; sources: number;
  active_run: Run | null; last_run: Run | null; runs: Run[]; published: Version | null;
  unpublished: { added: number; modified: number; removed: number }; unpublished_total: number;
  recent: PageEvent[];
  document: { gdoc_url: string | null; synced_version: number | null };
};
