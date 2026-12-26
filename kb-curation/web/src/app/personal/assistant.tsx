"use client";
import { ArrowUp, AtSign, Brain, Check, ChevronRight, Copy, CornerDownRight, FileText, Globe, List, Loader2, NotebookPen, Paperclip, Pencil, RotateCcw, Search,
  Sparkles, Square, ThumbsDown, ThumbsUp, TriangleAlert, Waypoints, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { RichMarkdown } from "@/components/chat/markdown";
import { api, API, isNetworkError, OFFLINE_MESSAGE } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { Cite } from "./answer";

/* The Personal KB / Team KB chat as an assistant (backend: app/assistant.py). It streams: the steps it takes (searching,
   reading a source, saving a note), its thinking summary, then the answer as it is written, in Markdown with clickable
   citations. When a request is unclear it asks one question with answer buttons. Answers can be copied, retried and
   saved as notes; your own messages can be edited, which replaces everything after them. */

export type Step = { id: string; tool: string; label: string; status: "running" | "done" | "error"; detail?: string };
export type Ask = { question: string; options: string[]; multiple: boolean };
export type Feedback = { rating: "up" | "down"; note: string; at: string };
export type Meta = { steps?: Step[]; thinking?: string; ask?: Ask; followups?: string[]; saved?: { id: number; title: string }[]; feedback?: Feedback;
  via?: string;                                         // "Claude", "Claude Code": said in Claude and saved back with the connector
  run?: { model: string; calls: number; context: number; out: number; ms: number } };   // how the answer was made
export type Msg = { id: number; role: "user" | "assistant"; content: string; citations: Cite[]; source_ids?: number[]; meta?: Meta;
  pending?: boolean; stopped?: boolean };
type Event =
  | { type: "step" } & Step | { type: "thinking" | "text"; delta: string } | { type: "retract"; text: string }
  | { type: "note"; source: { id: number; title: string } } | { type: "done"; chat: unknown; question: Msg; message: Msg }
  | { type: "followups"; message_id: number; questions: string[] } | { type: "ask"; message_id: number; ask: Ask } | { type: "error"; detail: string }
  | { type: "title"; chat: unknown };

const TEMP_USER = -1, TEMP_REPLY = -2;
/** claude-sonnet-5-5 → Sonnet 5.5; gpt-4.1 → GPT-4.1. */
const prettyModel = (m: string) => {
  const c = /claude-([a-z]+)-(\d+)-(\d+)/.exec(m);
  return c ? `${c[1][0].toUpperCase()}${c[1].slice(1)} ${c[2]}.${c[3]}` : m.replace(/^gpt-/, "GPT-");
};

/** Talk to a streaming chat endpoint. `body` adds the endpoint's own fields (chat_id, source_ids, about…). */
export function useAssistant<C>({ url, body, onChat, onNote, onError }: {
  url: string; body: () => Record<string, unknown>; onChat: (chat: C) => void; onNote?: (s: { id: number; title: string }) => void;
  onError: (message: string, question: string) => void;
}) {
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [busy, setBusy] = useState(false);
  const abort = useRef<AbortController | null>(null);
  const before = useRef<Msg[]>([]);                                   // the chat before this send: put back if it fails
  const patch = (id: number, f: (m: Msg) => Msg) => setMsgs((ms) => ms.map((m) => (m.id === id ? f(m) : m)));

  const send = useCallback(async (question: string, replaceFrom?: number) => {
    const q = question.trim();
    if (!q || busy) return;
    setBusy(true);
    const ctl = new AbortController();
    abort.current = ctl;
    setMsgs((ms) => {
      before.current = ms;
      const at = replaceFrom ? ms.findIndex((m) => m.id === replaceFrom) : -1;
      const kept = at >= 0 ? ms.slice(0, at) : ms;
      return [...kept, { id: TEMP_USER, role: "user", content: q, citations: [] },
        { id: TEMP_REPLY, role: "assistant", content: "", citations: [], meta: { steps: [] }, pending: true }];
    });
    let failed: string | null = null;
    try {
      const r = await fetch(`${API}${url}`, { method: "POST", credentials: "include", signal: ctl.signal, headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...body(), question: q, replace_from: replaceFrom ?? null }) });
      if (!r.ok || !r.body) {
        const j = await r.json().catch(() => ({}));
        throw new Error(typeof j.detail === "string" ? j.detail : `Request failed (${r.status})`);
      }
      const reader = r.body.getReader();
      const dec = new TextDecoder();
      let buf = "", replyId = TEMP_REPLY;
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let cut;
        while ((cut = buf.indexOf("\n\n")) >= 0) {
          const line = buf.slice(0, cut).trim();
          buf = buf.slice(cut + 2);
          if (!line.startsWith("data:")) continue;
          const ev = JSON.parse(line.slice(5)) as Event;
          if (ev.type === "text") patch(TEMP_REPLY, (m) => ({ ...m, content: m.content + ev.delta }));
          else if (ev.type === "retract") patch(TEMP_REPLY, (m) => ({ ...m, content: ev.text }));
          else if (ev.type === "thinking") patch(TEMP_REPLY, (m) => ({ ...m, meta: { ...m.meta, thinking: (m.meta?.thinking ?? "") + ev.delta } }));
          else if (ev.type === "step") {
            const { type: _t, ...st } = ev; void _t;
            patch(TEMP_REPLY, (m) => {
              const steps = m.meta?.steps ?? [];
              return { ...m, meta: { ...m.meta, steps: steps.some((x) => x.id === st.id) ? steps.map((x) => (x.id === st.id ? st : x)) : [...steps, st] } };
            });
          } else if (ev.type === "note") onNote?.(ev.source);
          else if (ev.type === "done") {
            replyId = ev.message.id;
            setMsgs((ms) => ms.map((m) => (m.id === TEMP_USER ? ev.question : m.id === TEMP_REPLY ? ev.message : m)));
            onChat(ev.chat as C);
            setBusy(false);                                          // follow-ups may still arrive: you can type meanwhile
          } else if (ev.type === "followups") patch(ev.message_id, (m) => ({ ...m, meta: { ...m.meta, followups: ev.questions } }));
          else if (ev.type === "ask") patch(ev.message_id, (m) => ({ ...m, meta: { ...m.meta, ask: ev.ask } }));
          else if (ev.type === "title") onChat(ev.chat as C);
          else if (ev.type === "error") failed = ev.detail;
        }
      }
      if (!failed && replyId === TEMP_REPLY) failed = "The answer stopped before it finished. Try again.";
    } catch (e) {
      if ((e as Error).name === "AbortError") {
        const stamp = -Date.now();                                    // not saved: give it ids of its own so the next send can't collide
        setMsgs((ms) => ms.map((m) => (m.id === TEMP_USER ? { ...m, id: stamp, stopped: true } : m.id === TEMP_REPLY ? { ...m, id: stamp - 1, pending: false, stopped: true } : m)));
      } else failed = isNetworkError(e) ? OFFLINE_MESSAGE : (e as Error).message;
    } finally {
      abort.current = null;
      setBusy(false);
    }
    if (failed) {
      setMsgs(before.current);
      onError(failed, q);
    }
  }, [busy, url, body, onChat, onNote, onError]);

  const stop = useCallback(() => abort.current?.abort(), []);
  return { msgs, setMsgs, busy, send, stop, patch };
}

/** Kept for callers outside the chat: the same renderer as the answers. */
export function Markdown({ text, cites, onCite }: { text: string; cites: Cite[]; onCite?: (c: Cite) => void }) {
  return <RichMarkdown text={text} cites={cites} onCite={onCite} />;
}

const ICON: Record<string, typeof Search> = { search_sources: Search, read_source: FileText, list_sources: List, save_note: NotebookPen,
  search_platform: Globe, read_article: FileText, atlas_recall: Waypoints, atlas_map: Waypoints, atlas_thread: Waypoints,
  atlas_item: Pencil, atlas_set_thread: Pencil, atlas_set_project: Pencil, atlas_link: Pencil };

/** What it did, as Claude shows it: one quiet line ("Searched twice · read 3 sources") that opens into each step and
 *  its thinking. Open, with the current step shimmering, while it works. */
function Activity({ meta, pending }: { meta?: Meta; pending?: boolean }) {
  const [open, setOpen] = useState(false);
  const steps = meta?.steps ?? [];
  const thinking = (meta?.thinking ?? "").trim();
  if (!steps.length && !thinking) return pending ? <p className="mb-3 flex items-center gap-2 text-[13px] text-muted"><span className="shimmer font-medium">Thinking…</span></p> : null;
  const show = open || pending;
  const reads = steps.filter((s) => s.tool === "read_source" || s.tool === "read_article").length;
  const searches = steps.filter((s) => s.tool === "search_sources" || s.tool === "search_platform").length;
  const summary = [searches && (searches === 1 ? "Searched once" : `Searched ${searches} times`), reads && `read ${reads} ${reads === 1 ? "source" : "sources"}`,
    steps.some((s) => s.tool === "save_note") && "saved a note"].filter(Boolean).join(" · ") || (thinking ? "Thought it through" : "");
  const running = steps.find((s) => s.status === "running");
  return (
    <div className="mb-3">
      <button type="button" onClick={() => setOpen((o) => !o)} disabled={pending}
        className="group/act flex items-center gap-1.5 rounded-lg py-0.5 text-[13px] text-neutral-500 hover:text-ink disabled:cursor-default">
        {pending ? <Loader2 className="size-3.5 animate-spin" /> : <Sparkles className="size-3.5 text-neutral-400 group-hover/act:text-ink" />}
        <span className={cn(pending && "shimmer font-medium")}>{pending ? (running?.label ?? (thinking && !steps.length ? "Thinking…" : "Working…")) : summary}</span>
        {!pending && <ChevronRight className={cn("size-3.5 transition-transform", open && "rotate-90")} />}
      </button>
      {show && (
        <ol className="relative ml-[7px] mt-2 space-y-2 border-l border-line pl-4">
          {thinking && <li><ThinkingBox text={thinking} live={!!pending && !steps.length} /></li>}
          {steps.map((s) => {
            const I = ICON[s.tool] ?? Sparkles;
            return (
              <li key={s.id} className="relative flex items-start gap-2 text-[12.5px] text-neutral-600">
                <span className="absolute -left-[21px] top-0.5 grid size-2.5 place-items-center rounded-full border border-line bg-white" />
                {s.status === "running" ? <Loader2 className="mt-0.5 size-3.5 shrink-0 animate-spin" /> : s.status === "error" ? <TriangleAlert className="mt-0.5 size-3.5 shrink-0 text-orange-600" /> : <I className="mt-0.5 size-3.5 shrink-0 text-neutral-400" />}
                <span className="min-w-0"><span className={cn(s.status === "running" && "shimmer")}>{s.label}</span>{s.detail && <span className="text-neutral-400"> · {s.detail}</span>}</span>
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}

function ThinkingBox({ text, live }: { text: string; live: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="text-[12.5px] text-neutral-500">
      <button type="button" onClick={() => setOpen((o) => !o)} className="flex items-center gap-1.5 font-medium hover:text-ink">
        <Brain className={cn("size-3.5", live && "animate-pulse")} /> {live ? "Thinking…" : "Thinking"} <ChevronRight className={cn("size-3 transition-transform", open && "rotate-90")} />
      </button>
      {(open || live) && <p className="mt-1 max-h-48 overflow-y-auto whitespace-pre-wrap leading-relaxed">{live ? text.slice(-700) : text}</p>}
    </div>
  );
}

/** A clarifying question's answers as Claude shows them: numbered rows (keys 1–9 pick one), a row to write your own,
 *  and for multiple choice, ticks and Continue. Once answered it folds to show what you chose. */
function AskCard({ ask, onAnswer, disabled, answered }: { ask: Ask; onAnswer: (text: string) => void; disabled: boolean; answered?: string }) {
  const [picked, setPicked] = useState<string[]>([]);
  const [other, setOther] = useState<string | null>(null);
  const live = answered === undefined;
  useEffect(() => {
    if (!live || disabled) return;
    const k = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.closest("input, textarea, [contenteditable]") || e.metaKey || e.ctrlKey || e.altKey) return;
      const i = Number(e.key) - 1;
      if (Number.isInteger(i) && i >= 0 && i < ask.options.length) {
        e.preventDefault();
        const o = ask.options[i];
        if (ask.multiple) setPicked((p) => (p.includes(o) ? p.filter((x) => x !== o) : [...p, o]));
        else onAnswer(o);
      }
    };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [live, disabled, ask, onAnswer]);
  if (!live) return <p className="mt-2 flex items-center gap-1.5 text-[12.5px] text-muted"><CornerDownRight className="size-3.5" /> You answered: <span className="font-medium text-neutral-700">{answered}</span></p>;
  const row = "group/opt flex w-full items-center gap-3 rounded-xl border px-3 py-2.5 text-left text-[14px] transition-colors disabled:opacity-50";
  return (
    <div className="mt-3 space-y-1.5" role={ask.multiple ? "group" : "radiogroup"} aria-label={ask.question}>
      {ask.options.map((o, i) => {
        const on = picked.includes(o);
        return (
          <button key={o} type="button" disabled={disabled} role={ask.multiple ? "checkbox" : "radio"} aria-checked={on}
            onClick={() => ask.multiple ? setPicked((p) => on ? p.filter((x) => x !== o) : [...p, o]) : onAnswer(o)}
            className={cn(row, on ? "border-ink bg-neutral-50" : "border-line bg-white hover:border-neutral-400 hover:bg-neutral-50")}>
            <span className={cn("grid size-6 shrink-0 place-items-center rounded-md border text-[11.5px] font-semibold",
              on ? "border-ink bg-ink text-white" : "border-line bg-subtle text-neutral-500 group-hover/opt:border-neutral-400")}>
              {ask.multiple && on ? <Check className="size-3.5" strokeWidth={3} /> : i + 1}
            </span>
            <span className="min-w-0 flex-1 text-neutral-800">{o}</span>
            {!ask.multiple && <ArrowUp className="size-3.5 rotate-90 text-neutral-300 group-hover/opt:text-ink" />}
          </button>
        );
      })}
      {other === null ? (
        <button type="button" disabled={disabled} onClick={() => setOther("")} className={cn(row, "border-dashed border-neutral-300 bg-white text-neutral-500 hover:border-neutral-400 hover:text-ink")}>
          <span className="grid size-6 shrink-0 place-items-center rounded-md border border-dashed border-neutral-300"><Pencil className="size-3" /></span> Something else…
        </button>
      ) : (
        <form onSubmit={(e) => { e.preventDefault(); if (other.trim()) onAnswer(other.trim()); }} className="flex items-center gap-2 rounded-xl border border-neutral-400 bg-white px-3 py-1.5">
          <Pencil className="size-3.5 shrink-0 text-neutral-400" />
          <input autoFocus value={other} onChange={(e) => setOther(e.target.value)} onKeyDown={(e) => e.key === "Escape" && setOther(null)} placeholder="Write your own answer"
            className="min-w-0 flex-1 bg-transparent py-1 text-[14px] outline-none" />
          <button type="submit" disabled={!other.trim() || disabled} aria-label="Send" className="grid size-7 place-items-center rounded-full bg-ink text-white disabled:opacity-30"><ArrowUp className="size-3.5" /></button>
        </form>
      )}
      <div className="flex items-center justify-between pt-0.5">
        <p className="text-[11.5px] text-neutral-400">{ask.multiple ? "Pick any that apply." : `Press 1–${Math.min(ask.options.length, 9)} to choose.`}</p>
        {ask.multiple && <button type="button" disabled={disabled || !picked.length} onClick={() => onAnswer(picked.join("; "))}
          className="rounded-lg bg-ink px-3 py-1.5 text-[13px] font-medium text-white disabled:opacity-40">Continue{picked.length ? ` with ${picked.length}` : ""}</button>}
      </div>
    </div>
  );
}

function IconBtn({ label, onClick, children, disabled, active }: { label: string; onClick: () => void; children: ReactNode; disabled?: boolean; active?: boolean }) {
  return <button type="button" aria-label={label} title={label} disabled={disabled} onClick={onClick} aria-pressed={active}
    className={cn("rounded-md p-1.5 hover:bg-neutral-100 disabled:opacity-40", active ? "text-ink" : "text-neutral-400 hover:text-ink")}>{children}</button>;
}

/** Thumbs up or down on an answer; a thumbs down asks what was wrong. */
function Rate({ m, onRated }: { m: Msg; onRated: (f: Feedback | null) => void }) {
  const [asking, setAsking] = useState(false);
  const [note, setNote] = useState("");
  const cur = m.meta?.feedback?.rating;
  const save = async (rating: "up" | "down" | null, text = "") => {
    try {
      const r = await api<{ feedback: Feedback | null }>(`/api/personal/messages/${m.id}/feedback`, { method: "PUT", body: { rating, note: text } });
      onRated(r.feedback);
    } catch { /* feedback is optional: leave it as it was */ }
  };
  return (
    <span className="relative inline-flex">
      <IconBtn label={cur === "up" ? "Take back: good answer" : "Good answer"} active={cur === "up"} onClick={() => save(cur === "up" ? null : "up")}>
        <ThumbsUp className="size-3.5" fill={cur === "up" ? "currentColor" : "none"} />
      </IconBtn>
      <IconBtn label={cur === "down" ? "Take back: bad answer" : "Bad answer"} active={cur === "down"} onClick={() => (cur === "down" ? save(null) : setAsking(true))}>
        <ThumbsDown className="size-3.5" fill={cur === "down" ? "currentColor" : "none"} />
      </IconBtn>
      {asking && (
        <form onSubmit={(e) => { e.preventDefault(); save("down", note); setAsking(false); setNote(""); }}
          className="rise absolute left-0 top-full z-30 mt-1 w-80 rounded-xl border border-line bg-white p-3 shadow-lg">
          <div className="flex items-center justify-between"><p className="text-[13px] font-semibold">What was wrong?</p>
            <button type="button" aria-label="Close" onClick={() => setAsking(false)} className="rounded p-0.5 text-neutral-400 hover:text-ink"><X className="size-3.5" /></button></div>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {["Not in my sources", "Wrong facts", "Missed the question", "Too long"].map((t) => (
              <button key={t} type="button" onClick={() => setNote((n) => (n ? `${n}; ${t}` : t))} className="rounded-full border border-line px-2 py-0.5 text-[11.5px] text-neutral-600 hover:border-neutral-400">{t}</button>
            ))}
          </div>
          <textarea autoFocus value={note} onChange={(e) => setNote(e.target.value)} rows={2} placeholder="Optional details"
            className="mt-2 w-full resize-none rounded-lg border border-line p-2 text-[13px] outline-none focus:border-neutral-400" />
          <button type="submit" className="mt-1.5 w-full rounded-lg bg-ink py-1.5 text-[13px] font-medium text-white">Send feedback</button>
        </form>
      )}
    </span>
  );
}

/** The sources an answer cited, as small cards under it. */
function SourcesRow({ cites, onCite, extra }: { cites: Cite[]; onCite: (c: Cite) => void; extra?: (c: Cite) => ReactNode }) {
  const seen = new Set<number>();
  const uniq = cites.filter((c) => !seen.has(c.source_id) && seen.add(c.source_id));
  return (
    <div className="mt-4">
      <p className="mb-1.5 text-[11.5px] font-medium uppercase tracking-wide text-neutral-400">Sources</p>
      <div className="flex flex-wrap gap-1.5">
        {uniq.map((c) => {
          const nums = cites.filter((x) => x.source_id === c.source_id).map((x) => x.n);
          return (
            <button key={c.source_id} onClick={() => onCite(c)} title={c.snippet.slice(0, 300)}
              className="flex max-w-[300px] items-center gap-2 rounded-lg border border-line bg-white py-1 pl-1.5 pr-2.5 text-[12.5px] transition-colors hover:border-neutral-400 hover:bg-subtle">
              <span className={cn("grid size-5 shrink-0 place-items-center rounded", c.atlas ? "bg-indigo-50 text-indigo-600" : "bg-blue-50 text-blue-600")}>{c.atlas ? <Waypoints className="size-3" /> : <FileText className="size-3" />}</span>
              <span className="truncate text-neutral-700">{c.title}{extra?.(c)}</span>
              <span className="shrink-0 text-[11px] tabular-nums text-neutral-400">{nums.join(", ")}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}

/** The conversation: your messages (editable), the assistant's answers with what it did, citations, actions and follow-ups. */
export function Thread({ msgs, busy, readOnly, onSend, onCite, onSaveNote, citeExtra, onPatch, atlas }: {
  msgs: Msg[]; busy: boolean; readOnly?: boolean; onSend: (text: string, replaceFrom?: number) => void; onCite: (c: Cite) => void;
  onSaveNote?: (m: Msg) => void; citeExtra?: (c: Cite) => ReactNode; onPatch?: (id: number, f: (m: Msg) => Msg) => void;
  atlas?: boolean;                        // the instant chat: its answers link into Atlas
}) {
  const [editing, setEditing] = useState<{ id: number; text: string } | null>(null);
  const [copied, setCopied] = useState<number | null>(null);
  const last = msgs[msgs.length - 1];
  const copy = async (m: Msg) => {
    await navigator.clipboard.writeText(m.content.replace(/\[(\d{1,3})\](?!\()/g, ""));
    setCopied(m.id); setTimeout(() => setCopied(null), 1500);
  };
  return (
    <div className="mx-auto max-w-[46rem] space-y-8">
      {msgs.map((m, i) => {
        if (m.role === "user") {
          const canEdit = !readOnly && !busy && m.id > 0;
          return editing?.id === m.id ? (
            <div key={m.id} className="ml-auto max-w-[85%] rounded-2xl border border-neutral-300 bg-white p-2 shadow-sm">
              <textarea autoFocus value={editing.text} onChange={(e) => setEditing({ ...editing, text: e.target.value })} rows={Math.min(8, editing.text.split("\n").length + 1)}
                onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); onSend(editing.text, m.id); setEditing(null); } if (e.key === "Escape") setEditing(null); }}
                className="w-full resize-none bg-transparent px-2 py-1 text-[15px] outline-none" />
              <div className="flex items-center justify-between gap-2 px-1 pb-1">
                <p className="px-1 text-[11px] text-muted">Sending replaces this message and everything after it.</p>
                <div className="flex gap-1.5">
                  <button className="rounded-lg px-2.5 py-1 text-xs font-medium hover:bg-neutral-100" onClick={() => setEditing(null)}>Cancel</button>
                  <button className="rounded-lg bg-ink px-2.5 py-1 text-xs font-medium text-white disabled:opacity-40" disabled={!editing.text.trim()} onClick={() => { onSend(editing.text, m.id); setEditing(null); }}>Send</button>
                </div>
              </div>
            </div>
          ) : (
            <div key={m.id} className="group flex items-start justify-end gap-1">
              {m.meta?.via && <span className="mt-2.5 shrink-0 text-[11px] font-medium text-[#c4684a]">In {m.meta.via}</span>}
              {canEdit && <span className="mt-1.5 opacity-0 transition-opacity group-hover:opacity-100"><IconBtn label="Edit message" onClick={() => setEditing({ id: m.id, text: m.content })}><Pencil className="size-3.5" /></IconBtn></span>}
              <p className="max-w-[80%] whitespace-pre-wrap rounded-2xl bg-neutral-100 px-4 py-2.5 text-[15px] leading-relaxed text-ink">{m.content}</p>
            </div>
          );
        }
        const prev = msgs[i - 1];
        const next = msgs[i + 1];
        const isLast = m === last;
        const streaming = !!m.pending && !!m.content;
        return (
          <div key={m.id} className="group">
            {m.meta?.via && <p className="mb-2 inline-flex items-center gap-1.5 rounded-full bg-[#d97757]/10 px-2 py-0.5 text-[11.5px] font-medium text-[#b35a3d]"><Sparkles className="size-3" /> From {m.meta.via}</p>}
            <Activity meta={m.meta} pending={m.pending && !m.content} />
            {(m.content || !m.pending) && (
              m.meta?.ask ? (
                <div className="rounded-2xl border border-line bg-white p-4 shadow-[0_1px_2px_rgba(0,0,0,0.04)]">
                  <p className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-brand"><Sparkles className="size-3" /> A quick question</p>
                  <RichMarkdown text={m.content} cites={m.citations} onCite={onCite} streaming={streaming} atlas={atlas} />
                  {!readOnly && <AskCard ask={m.meta.ask} disabled={busy || !isLast} onAnswer={(t) => onSend(t)} answered={isLast ? undefined : next?.role === "user" ? next.content : ""} />}
                </div>
              ) : (
                <RichMarkdown text={m.content} cites={m.citations} onCite={onCite} streaming={streaming} atlas={atlas} />
              )
            )}
            {m.stopped && <p className="mt-2 text-xs text-orange-700">Stopped. This answer was not saved.</p>}
            {m.citations.length > 0 && !m.pending && <SourcesRow cites={m.citations} onCite={onCite} extra={citeExtra} />}
            {!m.pending && m.id > 0 && (
              <div className={cn("mt-2 flex items-center gap-0.5 transition-opacity", !isLast && "opacity-0 group-hover:opacity-100")}>
                <IconBtn label={copied === m.id ? "Copied" : "Copy"} onClick={() => copy(m)}>{copied === m.id ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}</IconBtn>
                {!readOnly && prev?.role === "user" && prev.id > 0 && <IconBtn label="Retry" disabled={busy} onClick={() => onSend(prev.content, prev.id)}><RotateCcw className="size-3.5" /></IconBtn>}
                {!readOnly && onPatch && <Rate m={m} onRated={(f) => onPatch(m.id, (x) => ({ ...x, meta: { ...x.meta, feedback: f ?? undefined } }))} />}
                {onSaveNote && !readOnly && !m.meta?.ask && <IconBtn label="Save as note" onClick={() => onSaveNote(m)}><NotebookPen className="size-3.5" /></IconBtn>}
                {m.meta?.feedback?.rating === "down" && <span className="ml-1 text-[11.5px] text-neutral-400">Thanks, noted.</span>}
                {m.meta?.run && (
                  <span className="ml-auto flex items-center gap-1.5 pl-2 text-[11.5px] tabular-nums text-neutral-400" title={`Model ${m.meta.run.model} · ${m.meta.run.calls} model ${m.meta.run.calls === 1 ? "call" : "calls"} · read up to ${m.meta.run.context.toLocaleString()} tokens at once · wrote ${m.meta.run.out.toLocaleString()} tokens`}>
                    <span className="font-medium text-neutral-500">{prettyModel(m.meta.run.model)}</span>
                    <span>· {m.meta.run.ms < 60000 ? `${Math.max(1, Math.round(m.meta.run.ms / 1000))}s` : `${Math.floor(m.meta.run.ms / 60000)}m ${Math.round((m.meta.run.ms % 60000) / 1000)}s`}</span>
                    {m.meta.run.context > 0 && <span>· {m.meta.run.context >= 1000 ? `${Math.round(m.meta.run.context / 1000)}k` : m.meta.run.context} context</span>}
                  </span>
                )}
              </div>
            )}
            {isLast && !readOnly && !busy && !!m.meta?.followups?.length && (
              <div className="mt-4 divide-y divide-line overflow-hidden rounded-xl border border-line">
                {m.meta.followups.map((f) => (
                  <button key={f} onClick={() => onSend(f)} className="group/f flex w-full items-center gap-2.5 bg-white px-3.5 py-2.5 text-left text-[13.5px] text-neutral-700 transition-colors hover:bg-subtle hover:text-ink">
                    <CornerDownRight className="size-3.5 shrink-0 text-neutral-400 group-hover/f:text-brand" /> <span className="flex-1">{f}</span>
                    <ArrowUp className="size-3.5 rotate-45 text-neutral-300 opacity-0 transition-opacity group-hover/f:opacity-100" />
                  </button>
                ))}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

export type Mention = { id: number; title: string };

/** The message box, as in Claude: it grows as you type, Enter sends, Shift+Enter is a new line, Stop while an answer is
 *  written. Type @ to point this message at particular sources (shown as chips above the text). */
export function Composer({ value, onChange, onSend, onStop, busy, placeholder, onAttach, attachBusy, footer, disabled, sources, scope, onScope }: {
  value: string; onChange: (v: string) => void; onSend: () => void; onStop: () => void; busy: boolean; placeholder: string;
  onAttach?: () => void; attachBusy?: boolean; footer?: ReactNode; disabled?: boolean;
  sources?: Mention[]; scope?: Mention[]; onScope?: (s: Mention[]) => void;
}) {
  const box = useRef<HTMLTextAreaElement>(null);
  const [hi, setHi] = useState(0);
  useEffect(() => {                                           // C: write in the message box
    const f = () => box.current?.focus();
    window.addEventListener("pk:compose", f);
    return () => window.removeEventListener("pk:compose", f);
  }, []);
  useEffect(() => {
    const t = box.current;
    if (!t) return;
    t.style.height = "auto";
    t.style.height = `${Math.min(t.scrollHeight, 240)}px`;
  }, [value]);
  // "@word" just before the caret opens the source picker
  const at = /(?:^|\s)@([^\s@]*)$/.exec(value);
  const query = at ? at[1].toLowerCase() : null;
  const matches = useMemo(() => (query === null || !sources || !onScope ? [] : sources.filter((s) => !scope?.some((x) => x.id === s.id) && s.title.toLowerCase().includes(query)).slice(0, 6)),
    [query, sources, scope, onScope]);
  const pick = (s: Mention) => {
    onScope?.([...(scope ?? []), s]);
    const rest = value.replace(/@([^\s@]*)$/, "");
    onChange(rest.trim() ? rest.replace(/\s*$/, " ") : "");          // the words before it, then a space to go on typing
    setHi(0);
    box.current?.focus();
  };
  return (
    <div className="mx-auto max-w-[46rem]">
      <div className="relative rounded-[20px] border border-line bg-white p-2.5 shadow-[0_2px_12px_-4px_rgba(0,0,0,0.08)] transition-shadow focus-within:border-neutral-400 focus-within:shadow-[0_4px_20px_-6px_rgba(0,0,0,0.14)]">
        {!!matches.length && (
          <div className="rise absolute bottom-full left-2 z-30 mb-2 w-80 overflow-hidden rounded-xl border border-line bg-white p-1 shadow-lg" role="listbox" aria-label="Sources">
            <p className="px-2 pb-1 pt-1.5 text-[11px] font-medium uppercase tracking-wide text-neutral-400">Ask only about</p>
            {matches.map((s, i) => (
              <button key={s.id} type="button" role="option" aria-selected={i === hi} onMouseEnter={() => setHi(i)} onMouseDown={(e) => { e.preventDefault(); pick(s); }}
                className={cn("flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[13px]", i === hi ? "bg-neutral-100" : "")}>
                <FileText className="size-3.5 shrink-0 text-blue-600" /><span className="truncate">{s.title}</span>
              </button>
            ))}
          </div>
        )}
        {!!scope?.length && (
          <div className="flex flex-wrap gap-1.5 px-1.5 pb-1.5 pt-0.5">
            {scope.map((s) => (
              <span key={s.id} className="inline-flex max-w-[260px] items-center gap-1 rounded-md bg-blue-50 py-0.5 pl-1.5 pr-1 text-[12px] font-medium text-blue-800">
                <AtSign className="size-3 shrink-0" /><span className="truncate">{s.title}</span>
                <button type="button" aria-label={`Remove ${s.title}`} onClick={() => onScope?.(scope.filter((x) => x.id !== s.id))} className="rounded p-0.5 hover:bg-blue-100"><X className="size-3" /></button>
              </span>
            ))}
          </div>
        )}
        <textarea ref={box} rows={1} value={value} onChange={(e) => { onChange(e.target.value); setHi(0); }} placeholder={placeholder} aria-label="Message" disabled={disabled}
          onKeyDown={(e) => {
            if (matches.length) {
              if (e.key === "ArrowDown") { e.preventDefault(); setHi((h) => (h + 1) % matches.length); return; }
              if (e.key === "ArrowUp") { e.preventDefault(); setHi((h) => (h - 1 + matches.length) % matches.length); return; }
              if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); pick(matches[Math.min(hi, matches.length - 1)]); return; }
            }
            if (e.key === "Backspace" && !value && scope?.length) { onScope?.(scope.slice(0, -1)); return; }
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); if (!busy) onSend(); }
          }}
          className="block max-h-[240px] min-h-11 w-full resize-none bg-transparent px-2 py-1.5 text-[15px] leading-relaxed outline-none placeholder:text-neutral-400" />
        <div className="flex items-center gap-1">
          {onAttach && <button type="button" onClick={onAttach} disabled={attachBusy} aria-label="Add files to this project" title="Add files to this project"
            className="rounded-lg p-1.5 text-neutral-500 hover:bg-neutral-100 hover:text-ink disabled:opacity-50">{attachBusy ? <Loader2 className="size-4 animate-spin" /> : <Paperclip className="size-4" />}</button>}
          {sources && onScope && <button type="button" onClick={() => { onChange(value + (value && !value.endsWith(" ") ? " @" : "@")); box.current?.focus(); }} aria-label="Ask about particular sources" title="Ask about particular sources (@)"
            className="rounded-lg p-1.5 text-neutral-500 hover:bg-neutral-100 hover:text-ink"><AtSign className="size-4" /></button>}
          <span className="min-w-0 flex-1 truncate px-1 text-xs text-muted">{scope?.length ? `This message: only ${scope.length === 1 ? "this source" : `these ${scope.length} sources`}` : footer}</span>
          {busy ? (
            <button type="button" onClick={onStop} aria-label="Stop" title="Stop" className="flex size-8 items-center justify-center rounded-full bg-ink text-white hover:bg-neutral-700"><Square className="size-3" fill="currentColor" /></button>
          ) : (
            <button type="button" onClick={onSend} disabled={!value.trim() || disabled} aria-label="Send" title="Send" className="flex size-8 items-center justify-center rounded-full bg-brand text-white hover:bg-brand-dark disabled:bg-neutral-300"><ArrowUp className="size-4" /></button>
          )}
        </div>
      </div>
      <p className="mt-1.5 text-center text-[11px] text-neutral-400">The assistant can make mistakes. Check the cited sources for anything important.</p>
    </div>
  );
}

/** Starter prompts for an empty chat. */
export function Starters({ items, onPick }: { items: string[]; onPick: (s: string) => void }) {
  return (
    <div className="mt-7 grid gap-2 sm:grid-cols-2">
      {items.map((s) => (
        <button key={s} onClick={() => onPick(s)} className="group rounded-xl border border-line bg-white px-3.5 py-3 text-left text-[13.5px] text-neutral-700 transition-all hover:-translate-y-px hover:border-neutral-400 hover:text-ink hover:shadow-sm">
          {s}<ArrowUp className="ml-1 inline size-3.5 rotate-45 text-neutral-300 group-hover:text-brand" />
        </button>
      ))}
    </div>
  );
}
