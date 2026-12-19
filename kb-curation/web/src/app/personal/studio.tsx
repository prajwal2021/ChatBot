"use client";
import { BookOpen, CalendarRange, Check, Copy, Download, FileText, HelpCircle, Link2, Loader2, Newspaper, Printer, Scale, Sparkles } from "lucide-react";
import { useState } from "react";
import { api, API } from "@/lib/api";
import { cn } from "@/lib/utils";
import { RichMarkdown } from "@/components/chat/markdown";
import { Button, inputCls, Label, Modal, useToast } from "@/components/ui";
import type { Cite } from "./answer";

/* Personal KB, phase 5: Studio (documents written from your sources, saved as notes), Share & export for a chat, and
   the read-only chat that share links and printing show. Backend: app/pk_studio.py. */

export const STUDIO = [
  { kind: "briefing", label: "Briefing", hint: "Overview, key points, numbers and next steps", icon: Newspaper },
  { kind: "faq", label: "FAQ", hint: "The questions people will ask, answered", icon: HelpCircle },
  { kind: "study_guide", label: "Study guide", hint: "Main ideas, key terms, review questions", icon: BookOpen },
  { kind: "timeline", label: "Timeline", hint: "Every date, deadline and change, in order", icon: CalendarRange },
  { kind: "compare", label: "Comparison", hint: "Where sources agree and differ", icon: Scale },
] as const;
export type StudioKind = (typeof STUDIO)[number]["kind"];

/** Write a Studio document from the sources ticked in the project (or all of them), then open it. */
export function StudioDialog({ base, start, sources, onClose, onDone }: {
  base: string; start?: StudioKind; sources: { id: number; title: string }[]; onClose: () => void; onDone: (noteId: number) => void;
}) {
  const toast = useToast();
  const [kind, setKind] = useState<StudioKind>(start ?? "briefing");
  const [focus, setFocus] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const make = async () => {
    setBusy(true);
    setErr("");
    try {
      const r = await api<{ id: number; title: string }>(`${base}/studio`, { body: { kind, focus, source_ids: sources.map((s) => s.id) } });
      toast(`Saved “${r.title}” as a note.`);
      onDone(r.id);
    } catch (e) { setErr((e as Error).message); setBusy(false); }
  };
  return (
    <Modal title="Studio" width="max-w-xl" onClose={busy ? () => {} : onClose}
      footer={<><Button onClick={onClose} disabled={busy}>Cancel</Button><Button variant="primary" busy={busy} onClick={make}><Sparkles className="size-4" /> Create</Button></>}>
      <p className="mb-3 text-[13px] text-muted">A document written from {sources.length ? `the ${sources.length} ${sources.length === 1 ? "source" : "sources"} you ticked` : "every source in this project"}, following the project&apos;s instructions. It&apos;s saved as a note you can edit, search and ask about.</p>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3" role="radiogroup" aria-label="What to write">
        {STUDIO.map((t) => (
          <button key={t.kind} type="button" role="radio" aria-checked={kind === t.kind} disabled={busy} onClick={() => setKind(t.kind)}
            className={cn("rounded-xl border p-3 text-left transition-colors", kind === t.kind ? "border-ink bg-subtle ring-1 ring-ink" : "border-line hover:border-neutral-300")}>
            <t.icon className="size-4 text-neutral-600" />
            <span className="mt-1.5 block text-[13px] font-semibold">{t.label}</span>
            <span className="mt-0.5 block text-[11.5px] leading-snug text-muted">{t.hint}</span>
          </button>
        ))}
      </div>
      <div className="mt-4"><Label>Focus on <span className="font-normal text-muted">· optional</span></Label></div>
      <input className={inputCls} value={focus} onChange={(e) => setFocus(e.target.value)} disabled={busy} placeholder="e.g. what changed for part-time staff" />
      {busy && <p className="mt-3 flex items-center gap-2 text-[13px] text-muted"><Loader2 className="size-4 animate-spin" /> Writing from your sources. This can take up to a minute.</p>}
      {err && <p className="mt-3 rounded-lg bg-orange-50 px-3 py-2 text-[13px] text-orange-800">{err}</p>}
    </Modal>
  );
}

/** Share a chat read-only by link, or take it out as Markdown, Word or PDF. */
export function ShareExport({ base, chat, onClose, onChanged }: {
  base: string; chat: { id: number; title: string; share_token?: string | null }; onClose: () => void; onChanged: (token: string | null) => void;
}) {
  const toast = useToast();
  const [token, setToken] = useState<string | null>(chat.share_token ?? null);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
  const link = token ? `${window.location.origin}${basePath}/personal/shared/${token}` : "";
  const toggle = async () => {
    setBusy(true);
    try {
      const r = await api<{ token: string | null }>(`${base}/chats/${chat.id}/share`, { method: token ? "DELETE" : "POST", body: token ? undefined : {} });
      setToken(r.token);
      onChanged(r.token);
      toast(r.token ? "Link on: anyone signed in with it can read this chat." : "Link off: it no longer opens.");
    } catch (e) { toast((e as Error).message, true); } finally { setBusy(false); }
  };
  const file = (f: string) => `${API}${base}/chats/${chat.id}/export?format=${f}`;
  return (
    <Modal title="Share and export" width="max-w-lg" onClose={onClose}>
      <p className="mb-3 truncate text-[13px] text-muted">“{chat.title}”</p>
      <section className="rounded-xl border border-line p-3.5">
        <div className="flex items-start gap-3">
          <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-subtle"><Link2 className="size-4" /></span>
          <div className="min-w-0 flex-1">
            <p className="text-[13.5px] font-semibold">Read-only link</p>
            <p className="text-[12.5px] text-muted">Anyone signed in to KB Curation who has the link can read this chat and its cited passages. They can&apos;t open your project or its files.</p>
          </div>
          <button type="button" role="switch" aria-checked={!!token} aria-label="Read-only link" disabled={busy} onClick={toggle}
            className={cn("relative mt-1 h-5 w-9 shrink-0 rounded-full transition-colors disabled:opacity-50", token ? "bg-ink" : "bg-neutral-300")}>
            <span className={cn("absolute top-0.5 size-4 rounded-full bg-white shadow transition-all", token ? "left-[18px]" : "left-0.5")} />
          </button>
        </div>
        {token && (
          <div className="mt-3 flex items-center gap-2 rounded-lg border border-line bg-subtle p-1.5 pl-2.5">
            <span className="min-w-0 flex-1 truncate font-mono text-[12px] text-neutral-700">{link}</span>
            <button type="button" onClick={async () => { await navigator.clipboard.writeText(link); setCopied(true); setTimeout(() => setCopied(false), 1500); }}
              className="flex shrink-0 items-center gap-1 rounded-md border border-line bg-white px-2 py-1 text-[11.5px] font-medium">{copied ? <><Check className="size-3" /> Copied</> : <><Copy className="size-3" /> Copy</>}</button>
          </div>
        )}
      </section>
      <p className="mb-2 mt-5 text-[11.5px] font-semibold uppercase tracking-wide text-neutral-500">Download</p>
      <div className="grid grid-cols-3 gap-2">
        <a href={file("docx")} className="flex flex-col items-center gap-1 rounded-xl border border-line p-3 text-[13px] font-medium hover:border-neutral-400 hover:bg-subtle"><FileText className="size-5 text-blue-600" /> Word</a>
        <a href={file("md")} className="flex flex-col items-center gap-1 rounded-xl border border-line p-3 text-[13px] font-medium hover:border-neutral-400 hover:bg-subtle"><Download className="size-5 text-neutral-600" /> Markdown</a>
        <a href={`${basePath}${base.replace("/api/personal/projects", "/personal")}/print?chat=${chat.id}`} target="_blank" rel="noreferrer"
          className="flex flex-col items-center gap-1 rounded-xl border border-line p-3 text-[13px] font-medium hover:border-neutral-400 hover:bg-subtle"><Printer className="size-5 text-neutral-600" /> PDF</a>
      </div>
      <p className="mt-2 text-[11.5px] text-muted">PDF opens a print view: choose <b>Save as PDF</b> in the print dialog.</p>
    </Modal>
  );
}

export type DocMsg = { id: number; role: "user" | "assistant"; content: string; citations: Cite[]; meta?: { via?: string } };

/** A chat laid out as a document: for share links and for printing. */
export function ChatDocument({ title, subtitle, msgs, printing }: { title: string; subtitle: string; msgs: DocMsg[]; printing?: boolean }) {
  return (
    <article className={cn("mx-auto max-w-[46rem]", printing && "print:max-w-none")}>
      <header className="mb-8 border-b border-line pb-5">
        <h1 className="text-[26px] font-semibold tracking-tight">{title}</h1>
        <p className="mt-1 text-[13px] text-muted">{subtitle}</p>
      </header>
      <div className="space-y-7">
        {msgs.map((m) => m.role === "user" ? (
          <div key={m.id} className="break-inside-avoid">
            <p className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-neutral-400">Question</p>
            <p className="whitespace-pre-wrap rounded-2xl bg-neutral-100 px-4 py-2.5 text-[15px] print:bg-transparent print:px-0 print:font-semibold">{m.content}</p>
          </div>
        ) : (
          <div key={m.id}>
            {m.meta?.via && <p className="mb-1 text-[11.5px] font-medium text-[#b35a3d]">From {m.meta.via}</p>}
            <RichMarkdown text={m.content} cites={m.citations} />
            {!!m.citations.length && (
              <ol className="mt-3 space-y-1 border-t border-line pt-2 text-[12px] text-muted">
                {m.citations.map((c) => <li key={c.n}><b className="text-neutral-700">[{c.n}] {c.title}</b>: “{c.snippet.slice(0, 220).trim()}…”</li>)}
              </ol>
            )}
          </div>
        ))}
      </div>
    </article>
  );
}

