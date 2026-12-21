"use client";
/* The panel beside the map: what Atlas knows about the project or conversation you picked, and what you can change. */
import { ArrowRight, BookOpenText, Check, CircleAlert, Copy, Link2, MoreHorizontal, Pencil, Plus, Quote, RefreshCw, ShieldCheck, Trash2, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { cn, plural } from "@/lib/utils";
import { useToast } from "@/components/ui";
import { DONE_ICON, KIND, KINDS, LINK, LOOSE_COLOR, ORIGIN, STATE, continuePrompt, day, live, type AItem, type AProject, type AThread, type Graph, type ItemKind,
  type LinkKind, type Pick, type Spot, type ThreadState } from "@/lib/atlas";

const BASE = "/api/personal/atlas";
type Props = { g: Graph; pick: Pick; onPick: (p: Pick) => void; onSpot: (s: Spot) => void; onAsk: (projectId: number | null) => void; reload: () => void };

function useRun(reload: () => void) {
  const toast = useToast();
  return async (fn: () => Promise<unknown>, done?: string) => {
    try { await fn(); reload(); if (done) toast(done); } catch (e) { toast((e as Error).message, true); }
  };
}

function Menu({ children, label }: { children: (close: () => void) => React.ReactNode; label: string }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const h = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    window.addEventListener("mousedown", h);
    return () => window.removeEventListener("mousedown", h);
  }, [open]);
  return (
    <div ref={ref} className="relative">
      <button type="button" aria-label={label} aria-expanded={open} onClick={() => setOpen((o) => !o)} className="grid size-7 place-items-center rounded-lg text-neutral-500 hover:bg-neutral-100 hover:text-ink"><MoreHorizontal className="size-4" /></button>
      {open && <div role="menu" className="rise absolute right-0 top-full z-30 mt-1 w-56 rounded-xl border border-line bg-white p-1 shadow-lg">{children(() => setOpen(false))}</div>}
    </div>
  );
}
const MI = ({ onClick, children, danger }: { onClick: () => void; children: React.ReactNode; danger?: boolean }) => (
  <button role="menuitem" type="button" onClick={onClick} className={cn("flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[13px]", danger ? "text-brand hover:bg-brand-soft" : "hover:bg-neutral-100")}>{children}</button>
);

/** A title you can click to rename. */
function Title({ value, onSave }: { value: string; onSave: (v: string) => void }) {
  const [edit, setEdit] = useState<string | null>(null);
  if (edit !== null) {
    return (
      <form onSubmit={(e) => { e.preventDefault(); if (edit.trim() && edit.trim() !== value) onSave(edit.trim()); setEdit(null); }}>
        <input autoFocus value={edit} onChange={(e) => setEdit(e.target.value)} onBlur={() => setEdit(null)} onKeyDown={(e) => e.key === "Escape" && setEdit(null)} aria-label="Name"
          className="w-full rounded-lg border border-neutral-400 bg-white px-2 py-1 text-[16px] font-semibold tracking-tight outline-none" />
      </form>
    );
  }
  return (
    <button type="button" onClick={() => setEdit(value)} title="Rename" className="group flex w-full items-start gap-1.5 text-left">
      <h2 className="text-[16px] font-semibold leading-snug tracking-tight text-ink">{value}</h2>
      <Pencil className="mt-1 size-3 shrink-0 text-neutral-300 group-hover:text-neutral-500" />
    </button>
  );
}

const Section = ({ title, count, children, action }: { title: string; count?: number; children: React.ReactNode; action?: React.ReactNode }) => (
  <section className="border-t border-line px-5 py-4">
    <div className="mb-2 flex items-center gap-2">
      <h3 className="text-[11px] font-semibold uppercase tracking-wider text-neutral-500">{title}</h3>
      {count != null && <span className="rounded-full bg-neutral-100 px-1.5 text-[10.5px] font-medium tabular-nums text-neutral-500">{count}</span>}
      <span className="ml-auto">{action}</span>
    </div>
    {children}
  </section>
);

/** One remembered thing: its text, the words it came from (click to see them in the conversation), and its state. */
export function ItemRow({ i, onSpot, reload, thread }: { i: AItem; onSpot: (s: Spot) => void; reload: () => void; thread?: string }) {
  const run = useRun(reload);
  const K = KIND[i.kind], off = !live(i);
  const set = (status: string) => run(() => api(`${BASE}/items/${i.id}`, { method: "PATCH", body: { status } }));
  const toggle = i.kind === "task" ? () => set(i.status === "open" ? "done" : "open") : i.kind === "question" ? () => set(i.status === "open" ? "answered" : "open")
    : i.kind === "decision" ? () => set(i.status === "active" ? "superseded" : "active") : null;
  const Icon = i.status === "done" || i.status === "answered" ? DONE_ICON : K.icon;
  return (
    <div className="group/item flex gap-2.5 py-2">
      <button type="button" disabled={!toggle} onClick={toggle ?? undefined}
        title={i.kind === "task" ? (i.status === "open" ? "Mark done" : "Mark open again") : i.kind === "question" ? (i.status === "open" ? "Mark answered" : "Mark open again") : i.kind === "decision" ? (i.status === "active" ? "Mark as no longer standing" : "Mark as standing") : K.label}
        className={cn("mt-0.5 grid size-5 shrink-0 place-items-center rounded-md border", K.bg, K.ring, toggle ? "cursor-pointer hover:brightness-95" : "cursor-default")}>
        <Icon className={cn("size-3", K.fg)} />
      </button>
      <div className="min-w-0 flex-1">
        <p className={cn("text-[13px] leading-snug text-neutral-800", off && "text-neutral-400 line-through")}>{i.text}</p>
        {i.detail && <p className="mt-0.5 text-[12px] leading-snug text-neutral-500">{i.detail}</p>}
        {off && <p className="mt-0.5 text-[11.5px] text-neutral-500"><span className="font-medium capitalize">{i.status}</span>{i.note ? `: ${i.note}` : ""}</p>}
        {i.quote && (
          <button type="button" onClick={() => onSpot({ thread: i.thread_id, at: i.at, quote: i.quote })} title={i.verified ? "See it in the conversation" : "Open the conversation"}
            className="mt-1 flex w-full items-start gap-1.5 rounded-md border-l-2 border-neutral-200 py-0.5 pl-2 text-left text-[12px] italic leading-snug text-neutral-500 hover:border-brand hover:text-neutral-800">
            <Quote className="mt-0.5 size-3 shrink-0 not-italic" /><span className="line-clamp-2">{i.quote}</span>
          </button>
        )}
        <p className="mt-1 flex items-center gap-2 text-[11px] text-neutral-400">
          {i.by_person ? <span>Added by you</span> : i.verified ? <span className="flex items-center gap-1 text-emerald-600"><ShieldCheck className="size-3" /> Found word for word</span>
            : <span className="flex items-center gap-1 text-amber-600" title="The AI's quote for this was not found in the conversation exactly. Check it against the conversation."><CircleAlert className="size-3" /> Quote not found exactly: check it</span>}
          {thread && <span className="truncate">· {thread}</span>}
          <button type="button" aria-label="Remove" title="Remove from memory" onClick={() => run(() => api(`${BASE}/items/${i.id}`, { method: "DELETE" }))}
            className="ml-auto opacity-0 hover:text-brand group-hover/item:opacity-100 focus:opacity-100"><Trash2 className="size-3" /></button>
        </p>
      </div>
    </div>
  );
}

function AddItem({ tid, reload }: { tid: number; reload: () => void }) {
  const run = useRun(reload);
  const [kind, setKind] = useState<ItemKind | null>(null);
  const [text, setText] = useState("");
  if (!kind) return <button type="button" onClick={() => setKind("decision")} className="flex items-center gap-1 text-[12px] font-medium text-neutral-500 hover:text-ink"><Plus className="size-3" /> Add</button>;
  return (
    <form className="mt-1 w-full" onSubmit={(e) => { e.preventDefault(); if (text.trim()) run(async () => { await api(`${BASE}/threads/${tid}/items`, { body: { kind, text: text.trim() } }); setText(""); setKind(null); }); }}>
      <div className="mb-1.5 flex flex-wrap gap-1">
        {KINDS.map((k) => <button key={k} type="button" onClick={() => setKind(k)} className={cn("rounded-full border px-2 py-0.5 text-[11px] font-medium", kind === k ? cn(KIND[k].bg, KIND[k].ring, KIND[k].fg) : "border-line text-neutral-500")}>{KIND[k].label}</button>)}
      </div>
      <div className="flex gap-1.5">
        <input autoFocus value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => e.key === "Escape" && setKind(null)} placeholder={`The ${KIND[kind].label.toLowerCase()}, in one sentence`} aria-label="What to remember"
          className="h-8 min-w-0 flex-1 rounded-lg border border-line px-2.5 text-[13px] outline-none focus:border-neutral-400" />
        <button type="submit" className="rounded-lg bg-ink px-2.5 text-[12px] font-medium text-white hover:bg-neutral-800">Add</button>
      </div>
    </form>
  );
}

function Items({ items, onSpot, reload, tid, titles }: { items: AItem[]; onSpot: (s: Spot) => void; reload: () => void; tid?: number; titles?: Map<number, string> }) {
  const [showOld, setShowOld] = useState(false);
  const now = items.filter(live), old = items.filter((i) => !live(i));
  return (
    <>
      {KINDS.map((k) => {
        const rows = now.filter((i) => i.kind === k);
        if (!rows.length) return null;
        return (
          <Section key={k} title={k === "decision" ? "Decisions that stand" : k === "task" ? "Still to do" : k === "question" ? "Open questions" : KIND[k].many} count={rows.length}>
            <div className="divide-y divide-line">{rows.map((i) => <ItemRow key={i.id} i={i} onSpot={onSpot} reload={reload} thread={titles?.get(i.thread_id)} />)}</div>
          </Section>
        );
      })}
      {(old.length > 0 || tid != null) && (
        <Section title="Done, answered or replaced" count={old.length} action={tid != null ? <AddItem tid={tid} reload={reload} /> : undefined}>
          {old.length > 0 && (showOld
            ? <div className="divide-y divide-line">{old.map((i) => <ItemRow key={i.id} i={i} onSpot={onSpot} reload={reload} thread={titles?.get(i.thread_id)} />)}</div>
            : <button type="button" onClick={() => setShowOld(true)} className="text-[12.5px] text-neutral-500 hover:text-ink">Show {plural(old.length, "item")}</button>)}
        </Section>
      )}
    </>
  );
}

function ThreadPanel({ t, g, onPick, onSpot, reload }: Props & { t: AThread }) {
  const run = useRun(reload);
  const toast = useToast();
  const [linking, setLinking] = useState(false);
  const [to, setTo] = useState<number | "">("");
  const [kind, setKind] = useState<LinkKind>("related");
  const items = g.items.filter((i) => i.thread_id === t.id).sort((a, b) => a.id - b.id);
  const links = g.links.filter((l) => l.src === t.id || l.dst === t.id);
  const by = new Map(g.threads.map((x) => [x.id, x]));
  const project = g.projects.find((p) => p.id === t.project_id);
  const patch = (body: object, done?: string) => run(() => api(`${BASE}/threads/${t.id}`, { method: "PATCH", body }), done);
  const copy = () => { navigator.clipboard.writeText(continuePrompt(t)); toast("Copied. Paste it into a new Claude chat with the Atlas connector on."); };
  return (
    <>
      <header className="px-5 pb-4 pt-5">
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1"><Title value={t.title} onSave={(title) => patch({ title })} /></div>
          <Menu label="More for this conversation">{(close) => (<>
            <MI onClick={() => { close(); copy(); }}><Copy className="size-3.5" /> Copy “continue in Claude” prompt</MI>
            <MI onClick={() => { close(); run(() => api(`${BASE}/threads/${t.id}/reread`, { method: "POST" }), "Reading it again from the start."); }}><RefreshCw className="size-3.5" /> Read it again</MI>
            <MI danger onClick={() => { close(); if (window.confirm(`Remove “${t.title}” and everything remembered from it? This cannot be undone.`)) run(async () => { await api(`${BASE}/threads/${t.id}`, { method: "DELETE" }); onPick(null); }); }}><Trash2 className="size-3.5" /> Remove from Atlas</MI>
          </>)}</Menu>
          <button type="button" onClick={() => onPick(null)} aria-label="Close" className="grid size-7 place-items-center rounded-lg text-neutral-500 hover:bg-neutral-100 hover:text-ink"><X className="size-4" /></button>
        </div>
        <p className="mt-1 text-[12px] text-neutral-500">{ORIGIN[t.origin]} · {day(t.started_at)}{day(t.started_at) !== day(t.last_at) ? ` to ${day(t.last_at)}` : ""} · {plural(t.messages, "message")} · {t.chars.toLocaleString()} characters</p>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-1.5 rounded-lg border border-line py-1 pl-2 pr-1 text-[12px]">
            <span className="size-2 rounded-full" style={{ background: STATE[t.state].dot }} />
            <select value={t.state} onChange={(e) => patch({ state: e.target.value as ThreadState })} aria-label="State" className="cursor-pointer bg-transparent pr-1 font-medium outline-none">
              {(Object.keys(STATE) as ThreadState[]).map((s) => <option key={s} value={s}>{STATE[s].label}</option>)}
            </select>
          </label>
          <label className="flex min-w-0 items-center gap-1.5 rounded-lg border border-line py-1 pl-2 pr-1 text-[12px]">
            <span className="size-2 shrink-0 rounded-full" style={{ background: project?.color || LOOSE_COLOR }} />
            <select value={t.project_id ?? 0} aria-label="Project" className="min-w-0 max-w-[180px] cursor-pointer truncate bg-transparent pr-1 font-medium outline-none"
              onChange={(e) => { const v = Number(e.target.value); patch(v ? { project_id: v } : { unfile: true }, v ? "Moved. It stays where you put it." : undefined); }}>
              <option value={0}>No project</option>
              {g.projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </label>
        </div>
        <div className="mt-3 flex gap-2">
          <button type="button" onClick={() => onSpot({ thread: t.id, at: null })} className="flex flex-1 items-center justify-center gap-1.5 whitespace-nowrap rounded-xl bg-ink px-3 py-2 text-[13px] font-medium text-white hover:bg-neutral-800"><BookOpenText className="size-3.5 shrink-0" /> Read conversation</button>
          <button type="button" onClick={copy} title="Copy a prompt that makes a new Claude chat pick this up" className="flex items-center justify-center gap-1.5 whitespace-nowrap rounded-xl border border-line px-3 py-2 text-[13px] font-medium hover:border-neutral-400"><ArrowRight className="size-3.5 shrink-0" /> Continue in Claude</button>
        </div>
        {t.status === "error" && <p className="mt-3 flex items-start gap-1.5 rounded-lg bg-orange-50 px-3 py-2 text-[12.5px] text-orange-800"><CircleAlert className="mt-0.5 size-3.5 shrink-0" /><span>{t.error || "It could not be read."} What was read so far is kept. Use Read it again from the menu.</span></p>}
        {(t.status === "reading" || t.status === "queued") && <p className="shimmer mt-3 text-[12.5px]">{t.status === "reading" ? "Reading it for decisions, tasks and links…" : "Waiting to be read…"}</p>}
        {t.status === "ready" && t.unread > 0 && <p className="mt-3 text-[12px] text-neutral-500">{t.unread.toLocaleString()} new characters are kept and will be read when the session ends or goes quiet.</p>}
      </header>
      {t.summary && <Section title="Summary"><p className="text-[13px] leading-relaxed text-neutral-700">{t.summary}</p>
        {!!t.topics.length && <div className="mt-2.5 flex flex-wrap gap-1">{t.topics.map((x) => <span key={x} className="rounded-full bg-neutral-100 px-2 py-0.5 text-[11px] text-neutral-600">{x}</span>)}</div>}</Section>}
      <Section title="Connected to" count={links.length} action={<button type="button" onClick={() => setLinking((l) => !l)} className="flex items-center gap-1 text-[12px] font-medium text-neutral-500 hover:text-ink"><Link2 className="size-3" /> Connect</button>}>
        {linking && (
          <form className="mb-2 flex flex-wrap gap-1.5 rounded-xl bg-subtle p-2" onSubmit={(e) => { e.preventDefault(); if (to) run(async () => { await api(`${BASE}/links`, { body: { src: t.id, dst: to, kind } }); setLinking(false); setTo(""); }); }}>
            <select value={kind} onChange={(e) => setKind(e.target.value as LinkKind)} aria-label="How" className="h-8 rounded-lg border border-line bg-white px-1.5 text-[12px]">
              {(Object.keys(LINK) as LinkKind[]).map((k) => <option key={k} value={k}>{LINK[k].label}</option>)}
            </select>
            <select value={to} onChange={(e) => setTo(Number(e.target.value) || "")} aria-label="Which conversation" className="h-8 min-w-0 flex-1 rounded-lg border border-line bg-white px-1.5 text-[12px]">
              <option value="">Pick a conversation</option>
              {g.threads.filter((x) => x.id !== t.id).map((x) => <option key={x.id} value={x.id}>{x.title}</option>)}
            </select>
            <button type="submit" disabled={!to} className="rounded-lg bg-ink px-2.5 text-[12px] font-medium text-white disabled:opacity-40">Connect</button>
          </form>
        )}
        {!links.length && !linking && <p className="text-[12.5px] text-neutral-400">Nothing yet. Atlas connects it when another conversation picks up the same work.</p>}
        <div className="space-y-1.5">
          {links.map((l) => {
            const other = by.get(l.src === t.id ? l.dst : l.src);
            if (!other) return null;
            return (
              <div key={l.id} className="group/link rounded-xl border border-line p-2.5">
                <div className="flex items-center gap-1.5 text-[11px] font-medium" style={{ color: LINK[l.kind].color }}>
                  <span className="uppercase tracking-wide">{l.src === t.id ? LINK[l.kind].label : LINK[l.kind].back}</span>
                  {l.by_person && <span className="font-normal text-neutral-400">· by you</span>}
                  <button type="button" aria-label="Remove this connection" onClick={() => run(() => api(`${BASE}/links/${l.id}`, { method: "DELETE" }))} className="ml-auto text-neutral-400 opacity-0 hover:text-brand group-hover/link:opacity-100 focus:opacity-100"><X className="size-3" /></button>
                </div>
                <button type="button" onClick={() => onPick({ type: "thread", id: other.id })} className="mt-0.5 block w-full truncate text-left text-[13px] font-medium text-ink hover:underline">{other.title}</button>
                {l.why && <p className="mt-0.5 text-[12px] leading-snug text-neutral-500">{l.why}</p>}
              </div>
            );
          })}
        </div>
      </Section>
      <Items items={items} onSpot={onSpot} reload={reload} tid={t.id} />
      {(t.folder || t.claude_project) && <Section title="Where it came from"><p className="break-all text-[12px] text-neutral-500">{t.claude_project ? `Claude project: ${t.claude_project}` : t.folder}</p></Section>}
    </>
  );
}

function ProjectPanel({ p, g, onPick, onSpot, onAsk, reload }: Props & { p: AProject | null }) {
  const run = useRun(reload);
  const threads = g.threads.filter((t) => (p ? t.project_id === p.id : t.project_id == null));
  const ids = new Set(threads.map((t) => t.id));
  const items = g.items.filter((i) => ids.has(i.thread_id));
  const titles = new Map(threads.map((t) => [t.id, t.title]));
  const others = g.projects.filter((x) => x.id !== p?.id);
  return (
    <>
      <header className="px-5 pb-4 pt-5">
        <div className="flex items-start gap-2">
          <span className="mt-1.5 size-3 shrink-0 rounded-full" style={{ background: p?.color || LOOSE_COLOR }} />
          <div className="min-w-0 flex-1">{p ? <Title value={p.name} onSave={(name) => run(() => api(`${BASE}/projects/${p.id}`, { method: "PATCH", body: { name } }))} /> : <h2 className="text-[16px] font-semibold tracking-tight">Not in a project yet</h2>}</div>
          {p && <Menu label="More for this project">{(close) => (<>
            {(["active", "paused", "done"] as const).filter((s) => s !== p.status).map((s) => <MI key={s} onClick={() => { close(); run(() => api(`${BASE}/projects/${p.id}`, { method: "PATCH", body: { status: s } })); }}><Check className="size-3.5" /> Mark {s}</MI>)}
            {others.slice(0, 8).map((o) => <MI key={o.id} onClick={() => { close(); if (window.confirm(`Move every conversation of “${p.name}” into “${o.name}” and remove “${p.name}”?`)) run(async () => { await api(`${BASE}/projects/${p.id}/merge`, { body: { into: o.id } }); onPick({ type: "project", id: o.id }); }); }}><ArrowRight className="size-3.5" /> <span className="truncate">Merge into {o.name}</span></MI>)}
            <MI danger onClick={() => { close(); if (window.confirm(`Remove the project “${p.name}”? Its conversations stay, out of any project.`)) run(async () => { await api(`${BASE}/projects/${p.id}`, { method: "DELETE" }); onPick(null); }); }}><Trash2 className="size-3.5" /> Remove the project</MI>
          </>)}</Menu>}
          <button type="button" onClick={() => onPick(null)} aria-label="Close" className="grid size-7 place-items-center rounded-lg text-neutral-500 hover:bg-neutral-100 hover:text-ink"><X className="size-4" /></button>
        </div>
        <p className="mt-1 text-[12px] text-neutral-500">{plural(threads.length, "conversation")}{p ? ` · ${p.status} · last active ${day(p.last_activity_at)}` : ". Move each into a project from its panel."}</p>
        {p && <button type="button" onClick={() => onAsk(p.id)} className="mt-3 w-full rounded-xl bg-ink px-3 py-2 text-[13px] font-medium text-white hover:bg-neutral-800">Ask about this project</button>}
      </header>
      {p?.summary && <Section title="Where it stands"><p className="text-[13px] leading-relaxed text-neutral-700">{p.summary}</p></Section>}
      {p?.left_off && <Section title="Where you left off"><p className="rounded-xl border border-amber-200 bg-amber-50/60 px-3 py-2 text-[13px] leading-relaxed text-neutral-800">{p.left_off}</p></Section>}
      {!!p?.next_steps.length && <Section title="Next"><ol className="space-y-1.5">{p.next_steps.map((s, n) => <li key={n} className="flex gap-2 text-[13px] leading-snug text-neutral-800"><span className="mt-px grid size-[18px] shrink-0 place-items-center rounded-full bg-neutral-100 text-[10.5px] font-semibold text-neutral-600">{n + 1}</span>{s}</li>)}</ol></Section>}
      <Section title="Conversations" count={threads.length}>
        <div className="space-y-0.5">
          {threads.map((t) => (
            <button key={t.id} type="button" onClick={() => onPick({ type: "thread", id: t.id })} className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left hover:bg-neutral-100">
              <span className="size-2 shrink-0 rounded-full" style={{ background: STATE[t.state].dot }} />
              <span className="min-w-0 flex-1 truncate text-[13px] text-ink">{t.title}</span>
              <span className="shrink-0 text-[11px] text-neutral-400">{day(t.last_at)}</span>
            </button>
          ))}
          {!threads.length && <p className="text-[12.5px] text-neutral-400">No conversations here yet.</p>}
        </div>
      </Section>
      <Items items={items} onSpot={onSpot} reload={reload} titles={titles} />
    </>
  );
}

export function Panel(props: Props) {
  const { g, pick } = props;
  if (!pick) return null;
  const t = pick.type === "thread" ? g.threads.find((x) => x.id === pick.id) : null;
  const p = pick.type === "project" ? g.projects.find((x) => x.id === pick.id) : null;
  if ((pick.type === "thread" && !t) || (pick.type === "project" && !p)) return null;
  return (
    <aside className="slidein scroll-thin absolute inset-y-0 right-0 z-20 w-full max-w-[420px] shrink-0 overflow-y-auto border-l border-line bg-white shadow-[-12px_0_32px_-20px_rgba(0,0,0,.25)] xl:static xl:w-[400px] xl:shadow-none">
      {t ? <ThreadPanel key={t.id} {...props} t={t} /> : <ProjectPanel key={p?.id ?? 0} {...props} p={p ?? null} />}
    </aside>
  );
}
