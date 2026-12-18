"use client";
import { usePathname, useSearchParams } from "next/navigation";
import { Suspense, useEffect } from "react";
import { API } from "@/lib/api";

/* Sends the page views and clicks of a signed-in person to the activity log (backend app/activity_log.py), in batches
   every few seconds and when the tab is hidden or closed. Only what was clicked is sent (its label, the element, the
   link), never anything typed. Nothing is kept when no one is signed in: the API refuses it. */

type Ev = { kind: "page" | "click"; at: string; path: string; title?: string; text?: string; el?: string; href?: string; area?: string; size?: string };

const queue: Ev[] = [];
let timer: ReturnType<typeof setTimeout> | null = null;

function session(): string {
  try {
    let s = sessionStorage.getItem("kb-sid");
    if (!s) { s = Math.random().toString(36).slice(2, 10) + Date.now().toString(36); sessionStorage.setItem("kb-sid", s); }
    return s;
  } catch { return ""; }
}

function flush(leaving = false) {
  if (timer) { clearTimeout(timer); timer = null; }
  if (!queue.length) return;
  const body = JSON.stringify({ session: session(), events: queue.splice(0, 200) });
  const url = `${API}/api/logs/events`;
  // text/plain needs no CORS preflight; a beacon still goes when the page is closing
  if (leaving && navigator.sendBeacon?.(url, new Blob([body], { type: "text/plain" }))) return;
  fetch(url, { method: "POST", body, credentials: "include", keepalive: true, headers: { "Content-Type": "text/plain" } }).catch(() => {});
}

function push(e: Omit<Ev, "at" | "path">) {
  queue.push({ ...e, at: new Date().toISOString(), path: location.pathname.slice((process.env.NEXT_PUBLIC_BASE_PATH ?? "").length) + location.search });
  if (queue.length >= 50) flush();
  else if (!timer) timer = setTimeout(flush, 4000);
}

const CLICKABLE = "a,button,summary,select,label,[role=button],[role=menuitem],[role=option],[role=tab],[role=radio],[role=checkbox],[role=switch],[role=link],input[type=checkbox],input[type=radio],input[type=submit]";

function label(el: Element): string {
  const own = el.getAttribute("aria-label") || el.getAttribute("title") || (el as HTMLInputElement).value && (el as HTMLInputElement).type === "submit" && (el as HTMLInputElement).value;
  const text = own || (el as HTMLElement).innerText || el.textContent || "";
  return text.replace(/\s+/g, " ").trim().slice(0, 140);
}

/** Where on the page: the nearest named region (dialog, menu, side menu, header…). */
function area(el: Element): string {
  const box = el.closest("[role=dialog],[role=menu],[role=listbox],aside,header,nav,form,main,section");
  if (!box) return "";
  return (box.getAttribute("aria-label") || box.getAttribute("role") || box.tagName.toLowerCase()).slice(0, 80);
}

function Tracker() {
  const path = usePathname();
  const params = useSearchParams().toString();
  useEffect(() => {                                           // a page view each time the address changes
    const t = setTimeout(() => push({ kind: "page", title: document.title, size: `${innerWidth}×${innerHeight}` }), 400);   // after the title settles
    return () => clearTimeout(t);
  }, [path, params]);
  useEffect(() => {
    const click = (e: MouseEvent) => {
      const el = (e.target as Element | null)?.closest?.(CLICKABLE);
      if (!el || el.closest("[data-no-log]")) return;
      const role = el.getAttribute("role");
      push({ kind: "click", text: label(el), el: `${el.tagName.toLowerCase()}${role ? `[${role}]` : ""}`, href: (el as HTMLAnchorElement).href || undefined, area: area(el) });
    };
    const hide = () => { if (document.visibilityState === "hidden") flush(true); };
    const leave = () => flush(true);
    document.addEventListener("click", click, true);
    document.addEventListener("visibilitychange", hide);
    window.addEventListener("pagehide", leave);
    return () => { document.removeEventListener("click", click, true); document.removeEventListener("visibilitychange", hide); window.removeEventListener("pagehide", leave); };
  }, []);
  return null;
}

/** In the root layout: logs page views and clicks on every page of the app. */
export function ActivityTracker() {
  return <Suspense fallback={null}><Tracker /></Suspense>;
}
