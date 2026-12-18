"use client";
import { Activity, ArrowLeft, BookOpenCheck, Check, ChevronLeft, ChevronRight, Copy, Download, FileText, Globe, Link2, MessageSquare,
  MousePointerClick, Plug, Radio, RotateCcw, Search, Server, TriangleAlert, X } from "lucide-react";
import Link from "next/link";
import { Suspense, useEffect, useMemo, useState, type ReactNode } from "react";
import { API, useApi } from "@/lib/api";
import { useMe } from "@/lib/me";
import { useUrlState } from "@/lib/url-state";
import { cn } from "@/lib/utils";
import { ProfileMenu } from "@/components/account";
import { RichMarkdown } from "@/components/chat/markdown";
import { Drawer, ErrorNote, Loading, ToastProvider } from "@/components/ui";

/* Logs: everything signed-in people did in KB Curation (backend app/activity_log.py). Every Personal KB and Team KB
   chat turn in full, every API call, every page opened and every click. Only the accounts in KB_LOGS_VIEWERS see it;
   anyone else gets "not found". Filters live in the address, so a view can be bookmarked or shared with yourself. */

type Kind = "chat" | "api" | "page" | "click" | "connector";
type Row = { id: number; at: string; kind: Kind; user_id: number | null; user: string; session: string; path: string; method: string;
  status: number | null; ms: number | null; project_id: number | null; project: string; chat_id: number | null; summary: string; preview?: string; error?: string };
type Full = Row & { detail: Record<string, unknown>; ip: string; agent: string };
type Page = { items: Row[]; total: number; page: number; size: number;
  facets: { kinds: Record<Kind, number>; people: { id: number; name: string; count: number }[]; projects: { id: number; name: string; count: number }[] } };

const KIND: Record<Kind, { label: string; icon: typeof MessageSquare; cls: string }> = {
  chat: { label: "Chats", icon: MessageSquare, cls: "bg-violet-50 text-violet-700 ring-violet-200" },
  api: { label: "API calls", icon: Server, cls: "bg-sky-50 text-sky-700 ring-sky-200" },
  page: { label: "Page views", icon: Globe, cls: "bg-emerald-50 text-emerald-700 ring-emerald-200" },
  click: { label: "Clicks", icon: MousePointerClick, cls: "bg-amber-50 text-amber-800 ring-amber-200" },
  connector: { label: "Claude tools", icon: Plug, cls: "bg-orange-50 text-[#b35a3d] ring-orange-200" },
};
const RANGES = [["1h", "Last hour"], ["today", "Today"], ["7d", "7 days"], ["30d", "30 days"], ["all", "All time"], ["custom", "Custom"]] as const;

const time = (iso: string) => new Date(iso).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });
const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric", year: "numeric" });
const initials = (n: string) => n.split(/[\s@._-]+/).filter(Boolean).slice(0, 2).map((w) => w[0]!.toUpperCase()).join("") || "?";
const toggle = (csv: string, v: string) => { const s = new Set(csv.split(",").filter(Boolean)); if (s.has(v)) s.delete(v); else s.add(v); return [...s].join(","); };

export default function LogsPage() {
  return <ToastProvider><Suspense fallback={<Loading />}><Logs /></Suspense></ToastProvider>;
}

function Logs() {
  const me = useMe();
  const [q, setQ] = useUrlState<string>("q", "");
  const [typed, setTyped] = useState(q);
  const [kind, setKind] = useUrlState<string>("kind", "");
  const [user, setUser] = useUrlState<string>("user", "");
  const [project, setProject] = useUrlState<string>("project", "");
  const [status, setStatus] = useUrlState<string>("status", "");
  const [path, setPath] = useUrlState<string>("path", "");
  const [session, setSession] = useUrlState<string>("session", "");
  const [chat, setChat] = useUrlState<string>("chat", "");
  const [range, setRange] = useUrlState<string>("range", "7d");
  const [from, setFrom] = useUrlState<string>("from", "");
  const [to, setTo] = useUrlState<string>("to", "");
  const [page, setPage] = useUrlState<string>("page", "1");
  const [method, setMethod] = useUrlState<string>("method", "");
  const [tz, setTz] = useState<number | null>(null);           // the browser's UTC offset, once on screen (not while rendering on the server)
  useEffect(() => setTz(new Date().getTimezoneOffset()), []);  // eslint-disable-line react-hooks/set-state-in-effect
  const [live, setLive] = useState(false);
  const [open, setOpen] = useState<number | null>(null);
  useEffect(() => { const t = setTimeout(() => { if (typed !== q) { setQ(typed); setPage("1"); } }, 350); return () => clearTimeout(t); }, [typed]); // eslint-disable-line react-hooks/exhaustive-deps

  const params = useMemo(() => {
    const p = new URLSearchParams();
    const set = (k: string, v: string) => v && p.set(k, v);
    set("kind", kind); set("user", user); set("project", project); set("status", status); set("path", path); set("session", session); set("chat", chat);
    set("q", q); set("method", method);
    // the server works out where a named range starts (so the page renders the same on the server and here)
    if (range === "custom") { if (from) p.set("since", new Date(from).toISOString()); if (to) p.set("until", new Date(to).toISOString()); }
    else if (range !== "all") { p.set("range", range); p.set("tz", String(tz ?? 0)); }
    return p;
  }, [kind, user, project, status, path, session, chat, q, range, from, to, method, tz]);
  const list = useApi<Page>(me.data?.logs && tz !== null ? `/api/logs?${params}&page=${page}&size=50` : null, live ? 8000 : undefined);
  const d = list.data;
  const pages = d ? Math.max(1, Math.ceil(d.total / d.size)) : 1;
  const changed = (f: () => void) => { f(); setPage("1"); };
  const reset = () => { setMethod(""); setKind(""); setUser(""); setProject(""); setStatus(""); setPath(""); setSession(""); setChat(""); setQ(""); setTyped(""); setRange("7d"); setFrom(""); setTo(""); setPage("1"); };
  const anyFilter = kind || user || project || status || path || session || chat || q || method || range !== "7d";

  if (me.data && !me.data.logs) {
    return <Frame><div className="mx-auto max-w-md pt-24 text-center"><h1 className="text-lg font-semibold">Page not found</h1><p className="mt-1 text-sm text-muted">There is nothing here.</p></div></Frame>;
  }
  return (
    <Frame>
      <div className="grid min-h-0 flex-1 grid-cols-[272px_minmax(0,1fr)]">
        {/* filters */}
        <aside className="scroll-thin min-h-0 overflow-y-auto border-r border-line bg-[#f6f6f4] px-4 py-5">
          <div className="relative">
            <Search className="pointer-events-none absolute left-3 top-1/2 size-3.5 -translate-y-1/2 text-neutral-400" />
            <input value={typed} onChange={(e) => setTyped(e.target.value)} placeholder="Search everything" aria-label="Search the logs"
              className="h-9 w-full rounded-lg border border-line bg-white pl-8 pr-2 text-[13px] outline-none focus:border-neutral-400" />
          </div>
          <p className="mt-1.5 text-[11px] text-neutral-400">Questions, answers, pages, labels, request bodies.</p>

          <Group title="When">
            <div className="flex flex-wrap gap-1">
              {RANGES.map(([v, l]) => <Chip key={v} on={range === v} onClick={() => changed(() => setRange(v))}>{l}</Chip>)}
            </div>
            {range === "custom" && (
              <div className="mt-2 space-y-1.5">
                <label className="block text-[11.5px] text-muted">From<input type="datetime-local" value={from} onChange={(e) => changed(() => setFrom(e.target.value))} className="mt-0.5 h-8 w-full rounded-md border border-line bg-white px-2 text-[12.5px]" /></label>
                <label className="block text-[11.5px] text-muted">To<input type="datetime-local" value={to} onChange={(e) => changed(() => setTo(e.target.value))} className="mt-0.5 h-8 w-full rounded-md border border-line bg-white px-2 text-[12.5px]" /></label>
              </div>
            )}
          </Group>

          <Group title="What">
            {(Object.keys(KIND) as Kind[]).map((k) => (
              <Check2 key={k} on={kind.split(",").includes(k)} onClick={() => changed(() => setKind(toggle(kind, k)))} count={d?.facets.kinds[k]}>
                <span className={cn("grid size-5 place-items-center rounded ring-1", KIND[k].cls)}>{(() => { const I = KIND[k].icon; return <I className="size-3" />; })()}</span>{KIND[k].label}
              </Check2>
            ))}
          </Group>

          <Group title="API calls">
            <div className="flex gap-1">
              {[["", "All"], ["changes", "Only changes"]].map(([v, l]) => <Chip key={v} on={method === v} onClick={() => changed(() => setMethod(v))}>{l}</Chip>)}
            </div>
            <p className="mt-1 text-[11px] text-neutral-400">Only changes hides the GET calls pages make to load.</p>
          </Group>

          <Group title="People">
            {!d?.facets.people.length ? <p className="text-[12px] text-muted">No one in this time range.</p> : d.facets.people.map((p) => (
              <Check2 key={p.id} on={user.split(",").includes(String(p.id))} onClick={() => changed(() => setUser(toggle(user, String(p.id))))} count={p.count}>
                <span className="grid size-5 place-items-center rounded-full bg-neutral-200 text-[9.5px] font-semibold text-neutral-700">{initials(p.name)}</span>
                <span className="truncate">{p.name}</span>
              </Check2>
            ))}
          </Group>

          {!!d?.facets.projects.length && (
            <Group title="Personal KB projects">
              {d.facets.projects.map((p) => (
                <Check2 key={p.id} on={project.split(",").includes(String(p.id))} onClick={() => changed(() => setProject(toggle(project, String(p.id))))} count={p.count}>
                  <BookOpenCheck className="size-3.5 shrink-0 text-neutral-400" /><span className="truncate">{p.name}</span>
                </Check2>
              ))}
            </Group>
          )}

          <Group title="Result">
            <div className="flex gap-1">
              {[["", "All"], ["error", "Errors"], ["ok", "Worked"]].map(([v, l]) => <Chip key={v} on={status === v} onClick={() => changed(() => setStatus(v))}>{l}</Chip>)}
            </div>
          </Group>

          <Group title="Page or API path contains">
            <input value={path} onChange={(e) => changed(() => setPath(e.target.value))} placeholder="e.g. /personal or /servicenow" aria-label="Path contains"
              className="h-8 w-full rounded-lg border border-line bg-white px-2.5 text-[12.5px] outline-none focus:border-neutral-400" />
          </Group>

          {(session || chat) && (
            <Group title="Narrowed to">
              {session && <Pill onClear={() => changed(() => setSession(""))}>One browser tab · {session.slice(0, 8)}</Pill>}
              {chat && <Pill onClear={() => changed(() => setChat(""))}>Chat #{chat}</Pill>}
            </Group>
          )}
          {anyFilter && <button onClick={reset} className="mt-5 flex items-center gap-1.5 text-[12.5px] font-medium text-neutral-600 hover:text-ink"><RotateCcw className="size-3.5" /> Reset filters</button>}
        </aside>

        {/* the list */}
        <main className="flex min-h-0 flex-col">
          <div className="flex flex-wrap items-center gap-3 border-b border-line bg-white px-6 py-3">
            <h1 className="text-[17px] font-semibold tracking-tight">Activity</h1>
            <span className="text-[13px] text-muted">{d ? `${d.total.toLocaleString()} ${d.total === 1 ? "entry" : "entries"}` : "Loading…"}</span>
            <div className="ml-auto flex items-center gap-2">
              <button onClick={() => setLive((l) => !l)} aria-pressed={live}
                className={cn("flex h-8 items-center gap-1.5 rounded-lg border px-2.5 text-[12.5px] font-medium", live ? "border-emerald-300 bg-emerald-50 text-emerald-800" : "border-line bg-white text-neutral-700 hover:bg-subtle")}>
                <Radio className={cn("size-3.5", live && "animate-pulse")} /> {live ? "Live" : "Go live"}
              </button>
              <a href={`${API}/api/logs/export?${params}`} className="flex h-8 items-center gap-1.5 rounded-lg border border-line bg-white px-2.5 text-[12.5px] font-medium text-neutral-700 hover:bg-subtle">
                <Download className="size-3.5" /> Export CSV
              </a>
            </div>
          </div>
          <div className="scroll-thin min-h-0 flex-1 overflow-y-auto">
            {list.error && !d ? <div className="p-6"><ErrorNote>{list.error}</ErrorNote></div> : !d ? <Loading /> : !d.items.length ? (
              <div className="mx-auto max-w-sm pt-20 text-center"><Activity className="mx-auto size-6 text-neutral-300" /><p className="mt-2 text-sm text-muted">Nothing matches these filters.</p></div>
            ) : (
              <ol>
                {d.items.map((r, i) => {
                  const k = KIND[r.kind];
                  const head = i === 0 || day(d.items[i - 1].at) !== day(r.at) ? day(r.at) : null;
                  const bad = (r.status ?? 0) >= 400 || !!r.error;
                  return (
                    <li key={r.id}>
                      {head && <p className="sticky top-0 z-10 border-b border-line bg-subtle/95 px-6 py-1.5 text-[11.5px] font-semibold text-neutral-500 backdrop-blur">{head}</p>}
                      <button onClick={() => setOpen(r.id)} className={cn("group grid w-full grid-cols-[64px_150px_minmax(0,1fr)_auto] items-start gap-3 border-b border-line px-6 py-2.5 text-left hover:bg-subtle",
                        open === r.id && "bg-neutral-100")}>
                        <span className="pt-0.5 font-mono text-[12px] tabular-nums text-neutral-500">{time(r.at)}</span>
                        <span className="flex min-w-0 items-center gap-2">
                          <span className="grid size-6 shrink-0 place-items-center rounded-full bg-neutral-200 text-[10px] font-semibold text-neutral-700">{initials(r.user || "?")}</span>
                          <span className="truncate text-[13px] font-medium">{r.user || "—"}</span>
                        </span>
                        <span className="min-w-0">
                          <span className="flex items-center gap-2">
                            <span className={cn("inline-flex shrink-0 items-center gap-1 rounded-md px-1.5 py-0.5 text-[10.5px] font-semibold ring-1", k.cls)}><k.icon className="size-3" />{r.kind === "api" ? r.method : k.label.replace(/s$/, "").replace("API call", "API")}</span>
                            <span className="truncate text-[13.5px] text-ink">{r.summary || r.path}</span>
                          </span>
                          <span className="mt-0.5 block truncate text-[12px] text-muted">
                            {(r.kind === "chat" ? [r.path, r.preview] : r.kind === "api" ? [r.project, r.preview] : r.kind === "click" ? [r.preview, r.path] : [r.path]).filter(Boolean).join(" · ")}
                          </span>
                        </span>
                        <span className="flex items-center gap-2 pt-0.5 text-[11.5px] tabular-nums text-neutral-500">
                          {bad && <span className="inline-flex items-center gap-1 rounded bg-orange-50 px-1.5 py-0.5 font-semibold text-orange-700"><TriangleAlert className="size-3" />{r.status ?? "error"}</span>}
                          {!bad && r.status && <span className="text-emerald-700">{r.status}</span>}
                          {r.ms != null && <span>{r.ms < 1000 ? `${r.ms} ms` : `${(r.ms / 1000).toFixed(1)} s`}</span>}
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ol>
            )}
          </div>
          {d && pages > 1 && (
            <div className="flex items-center justify-between border-t border-line bg-white px-6 py-2.5 text-[12.5px] text-muted">
              <span>{((d.page - 1) * d.size + 1).toLocaleString()}–{Math.min(d.page * d.size, d.total).toLocaleString()} of {d.total.toLocaleString()}</span>
              <div className="flex items-center gap-1">
                <button disabled={d.page <= 1} onClick={() => setPage(String(d.page - 1))} aria-label="Newer" className="rounded-md p-1.5 hover:bg-neutral-100 disabled:opacity-30"><ChevronLeft className="size-4" /></button>
                <span className="px-1 tabular-nums">Page {d.page} of {pages}</span>
                <button disabled={d.page >= pages} onClick={() => setPage(String(d.page + 1))} aria-label="Older" className="rounded-md p-1.5 hover:bg-neutral-100 disabled:opacity-30"><ChevronRight className="size-4" /></button>
              </div>
            </div>
          )}
        </main>
      </div>
      {open !== null && <Detail id={open} onClose={() => setOpen(null)}
        onSession={(sid) => { changed(() => setSession(sid)); setOpen(null); }} onChat={(cid) => { changed(() => setChat(String(cid))); setOpen(null); }} />}
    </Frame>
  );
}

function Frame({ children }: { children: ReactNode }) {
  return (
    <div className="flex h-full flex-col bg-white">
      <header className="shrink-0 bg-[#161616] text-white">
        <div className="flex items-center gap-2.5 px-6 py-2.5">
          <Link href="/" className="flex items-center gap-2.5">
            <div className="flex size-7 items-center justify-center rounded-lg bg-brand"><BookOpenCheck className="size-4" /></div>
            <span className="text-[15px] font-semibold tracking-tight">KB Curation</span>
          </Link>
          <span className="ml-2 flex items-center gap-1.5 rounded-full bg-white/10 px-2.5 py-0.5 text-xs text-neutral-300"><Activity className="size-3" /> Logs</span>
          <span className="ml-auto" />
          <Link href="/" className="flex items-center gap-1.5 rounded-lg px-2 py-1 text-[13px] text-neutral-300 hover:bg-white/10 hover:text-white"><ArrowLeft className="size-3.5" /> Back</Link>
          <ProfileMenu />
        </div>
      </header>
      {children}
    </div>
  );
}

function Group({ title, children }: { title: string; children: ReactNode }) {
  return <section className="mt-5"><p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-neutral-500">{title}</p><div className="space-y-0.5">{children}</div></section>;
}
function Chip({ on, onClick, children }: { on: boolean; onClick: () => void; children: ReactNode }) {
  return <button onClick={onClick} aria-pressed={on} className={cn("rounded-md border px-2 py-1 text-[12px] font-medium", on ? "border-ink bg-ink text-white" : "border-line bg-white text-neutral-700 hover:border-neutral-400")}>{children}</button>;
}
function Check2({ on, onClick, count, children }: { on: boolean; onClick: () => void; count?: number; children: ReactNode }) {
  return (
    <button onClick={onClick} aria-pressed={on} className={cn("flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[13px]", on ? "bg-white shadow-[0_0_0_1px_var(--color-ink)]" : "hover:bg-neutral-200/50")}>
      <span className={cn("grid size-3.5 shrink-0 place-items-center rounded border", on ? "border-ink bg-ink text-white" : "border-neutral-300 bg-white")}>{on && <Check className="size-2.5" strokeWidth={3} />}</span>
      <span className="flex min-w-0 flex-1 items-center gap-2">{children}</span>
      {count != null && <span className="text-[11px] tabular-nums text-neutral-400">{count.toLocaleString()}</span>}
    </button>
  );
}
function Pill({ children, onClear }: { children: ReactNode; onClear: () => void }) {
  return <span className="mb-1 inline-flex items-center gap-1 rounded-md bg-white px-2 py-1 text-[12px] font-medium shadow-[0_0_0_1px_var(--color-line)]">{children}<button aria-label="Clear" onClick={onClear} className="rounded p-0.5 text-neutral-400 hover:text-ink"><X className="size-3" /></button></span>;
}

/** Everything about one entry. A chat shows the question and the whole answer as the person saw it, then each step. */
function Detail({ id, onClose, onSession, onChat }: { id: number; onClose: () => void; onSession: (s: string) => void; onChat: (c: number) => void }) {
  const q = useApi<Full>(`/api/logs/${id}`);
  const r = q.data;
  const [copied, setCopied] = useState(false);
  const det = (r?.detail ?? {}) as Record<string, unknown>;
  const k = r ? KIND[r.kind] : null;
  const row = (label: string, value: ReactNode) => value ? <div className="grid grid-cols-[110px_minmax(0,1fr)] gap-3 py-1.5 text-[13px]"><span className="text-muted">{label}</span><span className="min-w-0 break-words">{value}</span></div> : null;
  const json = (v: unknown) => <pre className="scroll-thin max-h-80 overflow-auto rounded-lg bg-[#0d1117] p-3 font-mono text-[12px] leading-relaxed text-neutral-100">{typeof v === "string" ? v : JSON.stringify(v, null, 2)}</pre>;
  const copy = async () => { await navigator.clipboard.writeText(JSON.stringify(r, null, 2)); setCopied(true); setTimeout(() => setCopied(false), 1500); };
  return (
    <Drawer onClose={onClose} title={r ? <span className="flex items-center gap-2">{k && <span className={cn("inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] font-semibold ring-1", k.cls)}><k.icon className="size-3" />{k.label.replace(/s$/, "")}</span>}<span className="truncate">{r.summary || r.path}</span></span> : "Loading…"}
      subtitle={r ? `${r.user || "—"} · ${day(r.at)} ${time(r.at)}` : undefined}>
      {q.error && !r ? <ErrorNote>{q.error}</ErrorNote> : !r ? <Loading /> : (
        <div className="space-y-6">
          {r.kind === "chat" && (
            <>
              <section>
                <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-neutral-500">Question</p>
                <p className="whitespace-pre-wrap rounded-2xl bg-neutral-100 px-4 py-2.5 text-[14px]">{String(det.question ?? "")}</p>
              </section>
              <section>
                <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-neutral-500">Answer</p>
                {det.error ? <p className="rounded-lg bg-orange-50 px-3 py-2 text-[13px] text-orange-800"><TriangleAlert className="mr-1 inline size-3.5" />{String(det.error)}</p> : null}
                {det.answer ? <div className="rounded-2xl border border-line p-4"><RichMarkdown text={String(det.answer)} cites={(det.citations as never) ?? []} /></div> : !det.error && <p className="text-[13px] text-muted">No answer.</p>}
              </section>
              {Array.isArray(det.steps) && det.steps.length > 0 && (
                <section>
                  <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-neutral-500">What it did</p>
                  <ol className="space-y-1 border-l border-line pl-3">{(det.steps as { label: string; detail?: string; status: string }[]).map((s, i) => (
                    <li key={i} className="text-[12.5px] text-neutral-700">{s.label}{s.detail && <span className="text-muted"> · {s.detail}</span>}{s.status === "error" && <span className="text-orange-700"> · failed</span>}</li>))}</ol>
                </section>
              )}
              {Array.isArray(det.citations) && det.citations.length > 0 && (
                <section>
                  <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-neutral-500">Cited passages</p>
                  <div className="space-y-2">{(det.citations as { n: number; title: string; snippet: string }[]).map((c) => (
                    <div key={c.n} className="rounded-lg border border-line p-2.5"><p className="flex items-center gap-1.5 text-[12.5px] font-semibold"><span className="grid h-[18px] min-w-[18px] place-items-center rounded bg-ink px-1 text-[10px] text-white">{c.n}</span><FileText className="size-3.5 text-blue-600" />{c.title}</p>
                      <p className="mt-1 line-clamp-4 text-[12.5px] text-neutral-600">{c.snippet}</p></div>))}</div>
                </section>
              )}
              {!!det.thinking && <details className="rounded-lg border border-line p-3"><summary className="cursor-pointer text-[12.5px] font-medium">Thinking</summary><p className="mt-2 whitespace-pre-wrap text-[12.5px] text-neutral-600">{String(det.thinking)}</p></details>}
              <section className="divide-y divide-line">
                {row("Where", String(det.chat_title ? `${r.path} · “${det.chat_title}”` : r.path))}
                {row("Model", det.model ? `${det.model} (${det.provider})` : "")}
                {row("Instructions", det.instructions ? "The project's instructions applied" : "")}
                {row("Asked back", det.ask ? `${(det.ask as { question: string }).question} (${((det.ask as { options: string[] }).options ?? []).join(" / ")})` : "")}
                {row("Saved notes", Array.isArray(det.saved) && det.saved.length ? (det.saved as { title: string }[]).map((x) => x.title).join(", ") : "")}
                {row("Sources picked", Array.isArray(det.source_ids) && det.source_ids.length ? (det.source_ids as number[]).join(", ") : "All in the project")}
                {row("Edited", det.edited_from ? `Replaced the conversation from message ${det.edited_from}` : "")}
              </section>
            </>
          )}
          {r.kind === "api" && (
            <section className="space-y-3">
              {row("Request", <span className="font-mono text-[12.5px]">{r.method} {r.path}</span>)}
              {row("Result", r.status ? <span className={cn("font-semibold", r.status >= 400 ? "text-orange-700" : "text-emerald-700")}>{r.status}</span> : "")}
              {det.body !== undefined && det.body !== null && <div><p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-neutral-500">Request body</p>{json(det.body)}</div>}
            </section>
          )}
          {r.kind === "connector" && (
            <section className="space-y-3">
              {row("Tool", <span className="font-mono text-[12.5px]">{String(det.tool ?? r.path)}</span>)}
              {row("From", String(det.via ?? ""))}
              <div><p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-neutral-500">What Claude asked for</p>{json(det.arguments ?? {})}</div>
              <div><p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-neutral-500">What it got back</p>{json(String(det.result ?? ""))}</div>
            </section>
          )}
          {(r.kind === "click" || r.kind === "page") && (
            <section className="divide-y divide-line">
              {row(r.kind === "click" ? "Clicked" : "Page", String(det.text ?? det.title ?? ""))}
              {row("Element", String(det.el ?? ""))}
              {row("In", String(det.area ?? ""))}
              {row("Link", det.href ? <span className="flex items-center gap-1 font-mono text-[12px]"><Link2 className="size-3" />{String(det.href)}</span> : "")}
              {row("Window", String(det.size ?? ""))}
            </section>
          )}
          <section className="divide-y divide-line border-t border-line pt-2">
            {row("Person", r.user)}
            {row("When", `${day(r.at)}, ${time(r.at)}`)}
            {row("Page", r.kind === "api" ? "" : r.path)}
            {row("Project", r.project)}
            {row("Took", r.ms != null ? `${r.ms.toLocaleString()} ms` : "")}
            {row("Browser tab", r.session ? <button onClick={() => onSession(r.session)} className="font-medium text-brand hover:underline">Everything in this tab →</button> : "")}
            {row("Chat", r.chat_id ? <button onClick={() => onChat(r.chat_id!)} className="font-medium text-brand hover:underline">Everything about chat #{r.chat_id} →</button> : "")}
            {row("Address", r.ip)}
            {row("Browser", <span className="text-[12px] text-muted">{r.agent}</span>)}
          </section>
          <details className="rounded-lg border border-line">
            <summary className="flex cursor-pointer items-center justify-between px-3 py-2 text-[12.5px] font-medium">Raw record
              <button onClick={(e) => { e.preventDefault(); copy(); }} className="flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11.5px] text-neutral-500 hover:bg-neutral-100">{copied ? <><Check className="size-3" /> Copied</> : <><Copy className="size-3" /> Copy</>}</button>
            </summary>
            <div className="px-3 pb-3">{json(r)}</div>
          </details>
        </div>
      )}
    </Drawer>
  );
}
