"use client";
import { ArrowUp, Brain, Check, ChevronRight, Copy, FileText, List, Loader2, NotebookPen, Paperclip, Pencil, RotateCcw, Search, Sparkles, Square, TriangleAlert } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { API, isNetworkError, OFFLINE_MESSAGE } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { Cite } from "./answer";

/* The Personal KB / Team KB chat as an assistant (backend: app/assistant.py). It streams: the steps it takes (searching,
   reading a source, saving a note), its thinking summary, then the answer as it is written, in Markdown with clickable
   citations. When a request is unclear it asks one question with answer buttons. Answers can be copied, retried and
   saved as notes; your own messages can be edited, which replaces everything after them. */

export type Step = { id: string; tool: string; label: string; status: "running" | "done" | "error"; detail?: string };
export type Ask = { question: string; options: string[]; multiple: boolean };
export type Meta = { steps?: Step[]; thinking?: string; ask?: Ask; followups?: string[]; saved?: { id: number; title: string }[] };
export type Msg = { id: number; role: "user" | "assistant"; content: string; citations: Cite[]; source_ids?: number[]; meta?: Meta;
  pending?: boolean; stopped?: boolean };
type Event =
  | { type: "step" } & Step | { type: "thinking" | "text"; delta: string } | { type: "retract"; text: string }
  | { type: "note"; source: { id: number; title: string } } | { type: "done"; chat: unknown; question: Msg; message: Msg }
  | { type: "followups"; message_id: number; questions: string[] } | { type: "ask"; message_id: number; ask: Ask } | { type: "error"; detail: string };

const TEMP_USER = -1, TEMP_REPLY = -2;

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
  return { msgs, setMsgs, busy, send, stop };
}

/** Markdown with GitHub tables and lists; [n] citations become numbered buttons. */
export function Markdown({ text, cites, onCite }: { text: string; cites: Cite[]; onCite?: (c: Cite) => void }) {
  const by = new Map(cites.map((c) => [c.n, c]));
  const src = text.replace(/\[(\d{1,3})\](?!\()/g, "[$1](#cite-$1)");
  return (
    <div className="md text-sm leading-relaxed">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={{
        a: ({ href, children }) => {
          const m = /^#cite-(\d+)$/.exec(href ?? "");
          if (m) {
            const c = by.get(Number(m[1]));
            return c ? <button type="button" onClick={() => onCite?.(c)} title={c.title} className="mx-0.5 inline-flex size-[18px] items-center justify-center rounded-full bg-ink align-[1px] text-[10px] font-semibold text-white no-underline hover:bg-brand">{c.n}</button>
              : <span className="mx-0.5 inline-flex size-[18px] items-center justify-center rounded-full bg-neutral-200 align-[1px] text-[10px] font-semibold text-neutral-600">{m[1]}</span>;
          }
          return <a href={href} target="_blank" rel="noreferrer noopener" className="font-medium underline underline-offset-2">{children}</a>;
        },
        p: ({ children }) => <p className="my-2 first:mt-0 last:mb-0">{children}</p>,
        ul: ({ children }) => <ul className="my-2 list-disc space-y-1 pl-5">{children}</ul>,
        ol: ({ children }) => <ol className="my-2 list-decimal space-y-1 pl-5">{children}</ol>,
        h1: ({ children }) => <h3 className="mb-2 mt-4 text-base font-semibold first:mt-0">{children}</h3>,
        h2: ({ children }) => <h3 className="mb-2 mt-4 text-base font-semibold first:mt-0">{children}</h3>,
        h3: ({ children }) => <h4 className="mb-1.5 mt-3 text-sm font-semibold first:mt-0">{children}</h4>,
        h4: ({ children }) => <h4 className="mb-1.5 mt-3 text-sm font-semibold first:mt-0">{children}</h4>,
        blockquote: ({ children }) => <blockquote className="my-2 border-l-2 border-neutral-300 pl-3 text-neutral-600">{children}</blockquote>,
        hr: () => <hr className="my-3 border-line" />,
        table: ({ children }) => <div className="my-3 overflow-x-auto rounded-lg border border-line"><table className="w-full border-collapse text-[13px]">{children}</table></div>,
        th: ({ children }) => <th className="border-b border-line bg-subtle px-3 py-1.5 text-left font-semibold">{children}</th>,
        td: ({ children }) => <td className="border-b border-line px-3 py-1.5 align-top">{children}</td>,
        pre: ({ children }) => <pre className="my-2 overflow-x-auto rounded-lg bg-[#161616] p-3 text-[12.5px] leading-relaxed text-neutral-100">{children}</pre>,
        code: ({ className, children }) => className ? <code className={className}>{children}</code>
          : <code className="rounded bg-neutral-100 px-1 py-0.5 font-mono text-[12.5px]">{children}</code>,
      }}>{src}</ReactMarkdown>
    </div>
  );
}

const ICON: Record<string, typeof Search> = { search_sources: Search, read_source: FileText, list_sources: List, save_note: NotebookPen };

/** What it did: a one-line summary that opens to each step and the thinking summary. Open while it works. */
function Activity({ meta, pending }: { meta?: Meta; pending?: boolean }) {
  const [open, setOpen] = useState(false);
  const steps = meta?.steps ?? [];
  const thinking = (meta?.thinking ?? "").trim();
  if (!steps.length && !thinking) return pending ? <p className="flex items-center gap-2 text-sm text-muted"><Loader2 className="size-4 animate-spin" /> Thinking…</p> : null;
  const show = open || pending;
  const reads = steps.filter((s) => s.tool === "read_source").length, searches = steps.filter((s) => s.tool === "search_sources").length;
  const summary = [searches && `${searches} ${searches === 1 ? "search" : "searches"}`, reads && `read ${reads} ${reads === 1 ? "source" : "sources"}`,
    steps.some((s) => s.tool === "save_note") && "saved a note"].filter(Boolean).join(" · ") || (thinking ? "Thought it through" : "");
  return (
    <div className="mb-2">
      {!pending && (
        <button type="button" onClick={() => setOpen((o) => !o)} className="flex items-center gap-1 text-xs font-medium text-muted hover:text-ink">
          <ChevronRight className={cn("size-3.5 transition-transform", open && "rotate-90")} /> {summary}
        </button>
      )}
      {show && (
        <div className={cn("space-y-1.5 border-l-2 border-line pl-3", !pending && "mt-1.5")}>
          {thinking && <ThinkingBox text={thinking} live={!!pending && !steps.length} />}
          {steps.map((s) => {
            const I = ICON[s.tool] ?? Sparkles;
            return (
              <p key={s.id} className="flex items-center gap-2 text-xs text-neutral-600">
                {s.status === "running" ? <Loader2 className="size-3.5 shrink-0 animate-spin" /> : s.status === "error" ? <TriangleAlert className="size-3.5 shrink-0 text-orange-600" /> : <I className="size-3.5 shrink-0 text-neutral-400" />}
                <span className="truncate">{s.label}</span>
                {s.detail && <span className="shrink-0 text-neutral-400">· {s.detail}</span>}
              </p>
            );
          })}
          {pending && steps.length > 0 && steps.every((s) => s.status !== "running") && <p className="flex items-center gap-2 text-xs text-muted"><Loader2 className="size-3.5 animate-spin" /> Working…</p>}
        </div>
      )}
    </div>
  );
}

function ThinkingBox({ text, live }: { text: string; live: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="text-xs text-neutral-500">
      <button type="button" onClick={() => setOpen((o) => !o)} className="flex items-center gap-1.5 font-medium hover:text-ink">
        <Brain className={cn("size-3.5", live && "animate-pulse")} /> {live ? "Thinking…" : "Thinking"} <ChevronRight className={cn("size-3 transition-transform", open && "rotate-90")} />
      </button>
      {(open || live) && <p className="mt-1 max-h-40 overflow-y-auto whitespace-pre-wrap leading-relaxed">{live ? text.slice(-600) : text}</p>}
    </div>
  );
}

/** A clarifying question's answers as buttons. Several may be picked when it allows more than one. */
function AskCard({ ask, onAnswer, disabled }: { ask: Ask; onAnswer: (text: string) => void; disabled: boolean }) {
  const [picked, setPicked] = useState<string[]>([]);
  return (
    <div className="mt-3">
      <div className="flex flex-wrap gap-2">
        {ask.options.map((o) => {
          const on = picked.includes(o);
          return (
            <button key={o} type="button" disabled={disabled} onClick={() => ask.multiple ? setPicked((p) => on ? p.filter((x) => x !== o) : [...p, o]) : onAnswer(o)}
              className={cn("flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-left text-[13px] font-medium disabled:opacity-50",
                on ? "border-ink bg-ink text-white" : "border-line bg-white hover:border-neutral-400")}>
              {ask.multiple && <span className={cn("flex size-3.5 items-center justify-center rounded border", on ? "border-white" : "border-neutral-300")}>{on && <Check className="size-2.5" strokeWidth={3} />}</span>}
              {o}
            </button>
          );
        })}
        {ask.multiple && <button type="button" disabled={disabled || !picked.length} onClick={() => onAnswer(picked.join("; "))}
          className="rounded-xl bg-ink px-3 py-1.5 text-[13px] font-medium text-white disabled:opacity-40">Send</button>}
      </div>
      <p className="mt-1.5 text-xs text-muted">Or type your own answer below.</p>
    </div>
  );
}

function IconBtn({ label, onClick, children, disabled }: { label: string; onClick: () => void; children: ReactNode; disabled?: boolean }) {
  return <button type="button" aria-label={label} title={label} disabled={disabled} onClick={onClick}
    className="rounded-md p-1.5 text-neutral-400 hover:bg-neutral-100 hover:text-ink disabled:opacity-40">{children}</button>;
}

/** The conversation: your messages (editable), the assistant's answers with what it did, citations, actions and follow-ups. */
export function Thread({ msgs, busy, readOnly, onSend, onCite, onSaveNote, citeExtra }: {
  msgs: Msg[]; busy: boolean; readOnly?: boolean; onSend: (text: string, replaceFrom?: number) => void; onCite: (c: Cite) => void;
  onSaveNote?: (m: Msg) => void; citeExtra?: (c: Cite) => ReactNode;
}) {
  const [editing, setEditing] = useState<{ id: number; text: string } | null>(null);
  const [copied, setCopied] = useState<number | null>(null);
  const last = msgs[msgs.length - 1];
  const copy = async (m: Msg) => {
    await navigator.clipboard.writeText(m.content.replace(/\[(\d{1,3})\](?!\()/g, ""));
    setCopied(m.id); setTimeout(() => setCopied(null), 1500);
  };
  return (
    <div className="mx-auto max-w-3xl space-y-6">
      {msgs.map((m, i) => {
        if (m.role === "user") {
          const canEdit = !readOnly && !busy && m.id > 0;
          return editing?.id === m.id ? (
            <div key={m.id} className="ml-auto max-w-[85%] rounded-2xl border border-neutral-300 bg-white p-2">
              <textarea autoFocus value={editing.text} onChange={(e) => setEditing({ ...editing, text: e.target.value })} rows={Math.min(8, editing.text.split("\n").length + 1)}
                onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); onSend(editing.text, m.id); setEditing(null); } if (e.key === "Escape") setEditing(null); }}
                className="w-full resize-none bg-transparent px-2 py-1 text-sm outline-none" />
              <div className="flex justify-end gap-2 px-1 pb-1">
                <button className="rounded-lg px-2.5 py-1 text-xs font-medium hover:bg-neutral-100" onClick={() => setEditing(null)}>Cancel</button>
                <button className="rounded-lg bg-ink px-2.5 py-1 text-xs font-medium text-white disabled:opacity-40" disabled={!editing.text.trim()} onClick={() => { onSend(editing.text, m.id); setEditing(null); }}>Send</button>
              </div>
              <p className="px-2 pb-1 text-[11px] text-muted">Sending replaces this message and everything after it.</p>
            </div>
          ) : (
            <div key={m.id} className="group flex items-start justify-end gap-1">
              {canEdit && <span className="mt-1 opacity-0 group-hover:opacity-100"><IconBtn label="Edit message" onClick={() => setEditing({ id: m.id, text: m.content })}><Pencil className="size-3.5" /></IconBtn></span>}
              <p className="max-w-[80%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-ink px-4 py-2.5 text-sm text-white">{m.content}</p>
            </div>
          );
        }
        const prev = msgs[i - 1];
        const isLast = m === last;
        return (
          <div key={m.id} className="group">
            <Activity meta={m.meta} pending={m.pending && !m.content} />
            {(m.content || !m.pending) && (
              <div className={cn("text-ink", m.meta?.ask && "rounded-2xl border border-blue-200 bg-blue-50/60 px-4 py-3")}>
                {m.meta?.ask && <p className="mb-1 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-blue-700"><Sparkles className="size-3" /> A quick question</p>}
                <Markdown text={m.content} cites={m.citations} onCite={onCite} />
                {m.pending && <span className="ml-0.5 inline-block h-4 w-1.5 animate-pulse rounded-sm bg-neutral-400 align-middle" />}
                {m.meta?.ask && isLast && !readOnly && <AskCard ask={m.meta.ask} disabled={busy} onAnswer={(t) => onSend(t)} />}
              </div>
            )}
            {m.stopped && <p className="mt-1 text-xs text-orange-700">Stopped. This answer was not saved.</p>}
            {m.citations.length > 0 && !m.pending && (
              <div className="mt-2.5 flex flex-wrap gap-1.5">
                {m.citations.map((c) => (
                  <button key={c.n} onClick={() => onCite(c)} title={c.snippet.slice(0, 300)} className="flex max-w-[320px] items-center gap-1.5 rounded-full border border-line bg-white px-2.5 py-1 text-xs hover:border-neutral-400">
                    <span className="flex size-4 shrink-0 items-center justify-center rounded-full bg-ink text-[10px] font-semibold text-white">{c.n}</span>
                    <span className="truncate">{c.title}{citeExtra?.(c)}</span>
                  </button>
                ))}
              </div>
            )}
            {!m.pending && m.id > 0 && (
              <div className={cn("mt-1 flex items-center gap-0.5", !isLast && "opacity-0 group-hover:opacity-100")}>
                <IconBtn label={copied === m.id ? "Copied" : "Copy"} onClick={() => copy(m)}>{copied === m.id ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}</IconBtn>
                {!readOnly && prev?.role === "user" && prev.id > 0 && <IconBtn label="Retry" disabled={busy} onClick={() => onSend(prev.content, prev.id)}><RotateCcw className="size-3.5" /></IconBtn>}
                {onSaveNote && !readOnly && !m.meta?.ask && <IconBtn label="Save as note" onClick={() => onSaveNote(m)}><NotebookPen className="size-3.5" /></IconBtn>}
              </div>
            )}
            {isLast && !readOnly && !busy && !!m.meta?.followups?.length && (
              <div className="mt-3 flex flex-col items-start gap-1.5">
                {m.meta.followups.map((f) => (
                  <button key={f} onClick={() => onSend(f)} className="flex items-center gap-1.5 rounded-xl border border-line bg-white px-3 py-1.5 text-left text-[13px] text-neutral-700 hover:border-neutral-400 hover:text-ink">
                    <ArrowUp className="size-3.5 rotate-45 text-neutral-400" /> {f}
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

/** The message box: Enter sends, Shift+Enter is a new line, it grows as you type; Stop while an answer is written. */
export function Composer({ value, onChange, onSend, onStop, busy, placeholder, onAttach, attachBusy, footer, disabled }: {
  value: string; onChange: (v: string) => void; onSend: () => void; onStop: () => void; busy: boolean; placeholder: string;
  onAttach?: () => void; attachBusy?: boolean; footer?: ReactNode; disabled?: boolean;
}) {
  const box = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const t = box.current;
    if (!t) return;
    t.style.height = "auto";
    t.style.height = `${Math.min(t.scrollHeight, 220)}px`;
  }, [value]);
  return (
    <div className="mx-auto max-w-3xl">
      <div className="rounded-2xl border border-line bg-white p-2 shadow-sm focus-within:border-neutral-400">
        <textarea ref={box} rows={1} value={value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} aria-label="Message" disabled={disabled}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); if (!busy) onSend(); } }}
          className="block max-h-[220px] min-h-10 w-full resize-none bg-transparent px-2 py-1.5 text-sm outline-none placeholder:text-neutral-400" />
        <div className="flex items-center gap-1">
          {onAttach && <button type="button" onClick={onAttach} disabled={attachBusy} aria-label="Add files to this project" title="Add files to this project"
            className="rounded-lg p-1.5 text-neutral-500 hover:bg-neutral-100 hover:text-ink disabled:opacity-50">{attachBusy ? <Loader2 className="size-4 animate-spin" /> : <Paperclip className="size-4" />}</button>}
          <span className="min-w-0 flex-1 truncate px-1 text-xs text-muted">{footer}</span>
          {busy ? (
            <button type="button" onClick={onStop} aria-label="Stop" title="Stop" className="flex size-8 items-center justify-center rounded-full bg-ink text-white hover:bg-neutral-700"><Square className="size-3" fill="currentColor" /></button>
          ) : (
            <button type="button" onClick={onSend} disabled={!value.trim() || disabled} aria-label="Send" title="Send" className="flex size-8 items-center justify-center rounded-full bg-ink text-white hover:bg-neutral-700 disabled:opacity-30"><ArrowUp className="size-4" /></button>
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
    <div className="mt-6 grid gap-2 sm:grid-cols-2">
      {items.map((s) => (
        <button key={s} onClick={() => onPick(s)} className="rounded-xl border border-line bg-white px-3.5 py-2.5 text-left text-[13px] text-neutral-700 hover:border-neutral-400 hover:text-ink">{s}</button>
      ))}
    </div>
  );
}
