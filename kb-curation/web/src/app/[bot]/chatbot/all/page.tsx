"use client";
import { ArrowLeft, Check, Pencil, Search, X } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";
import { api, useApi } from "@/lib/api";
import type { CbDocEntry, CbDocument } from "@/lib/cb";
import { useBot } from "@/components/shell";
import { Rich } from "@/components/rich";
import { Badge, Button, ErrorNote, inputCls, Loading, Page, useToast } from "@/components/ui";
import { cn } from "@/lib/utils";

const anchor = (kind: "c" | "e", id: number | null) => `${kind}-${id ?? "none"}`;
// one soft colour per category, so sections are easy to tell apart while scrolling
const HUES = ["#60a5fa", "#34d399", "#fbbf24", "#a78bfa", "#fb7185", "#22d3ee", "#fb923c", "#2dd4bf"];   // set inline: the card's own border colour would win over a class
const DOTS = ["bg-blue-400", "bg-emerald-400", "bg-amber-400", "bg-violet-400", "bg-rose-400", "bg-cyan-400", "bg-orange-400", "bg-teal-400"];

/** The whole chatbot KB on one page, the way the chatbot's document reads: sections by category, every entry in full, editable in place. */
export default function ChatbotSinglePage() {
  const bot = useBot();
  const q = useApi<CbDocument>(`/api/chatbots/${bot}/chatbot/document`);
  const [find, setFind] = useState("");
  const d = q.data;
  const f = find.trim().toLowerCase();
  const cats = useMemo(() => (d?.categories ?? []).map((c, i) => ({ ...c, hue: i % HUES.length,
    entries: f ? c.entries.filter((e) => e.title.toLowerCase().includes(f) || e.content.toLowerCase().includes(f)) : c.entries })).filter((c) => c.entries.length), [d, f]);
  const shown = cats.reduce((n, c) => n + c.entries.length, 0);

  return (
    <Page wide>
      <div className="mb-5 flex flex-wrap items-end justify-between gap-4">
        <div>
          <Link href={`/${bot}/chatbot`} className="mb-2 inline-flex items-center gap-1.5 text-[13px] text-muted hover:text-ink"><ArrowLeft className="size-4" /> By category</Link>
          <h1 className="text-[22px] font-semibold tracking-tight">Chatbot knowledge base, on one page</h1>
          <p className="mt-1 text-sm text-muted">Everything the chatbot KB holds, in order. Select Edit on any entry to change it here.</p>
        </div>
        <div className="relative w-80">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-neutral-400" />
          <input className={cn(inputCls, "pl-9")} placeholder="Find in the whole knowledge base" value={find} onChange={(e) => setFind(e.target.value)} />
        </div>
      </div>
      {q.error && <ErrorNote>{q.error}</ErrorNote>}
      {!d ? (!q.error && <Loading />) : d.entries === 0 ? <p className="text-sm text-muted">The chatbot KB is empty.</p> : (
        <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-[260px_minmax(0,1fr)]">
          <nav aria-label="Contents" className="scroll-thin sticky top-4 hidden max-h-[calc(100vh-7rem)] overflow-y-auto rounded-2xl border border-line bg-white p-3 text-[13px] lg:block">
            <p className="mb-2 px-2 text-xs font-medium text-muted">{shown} {shown === 1 ? "entry" : "entries"} in {cats.length} {cats.length === 1 ? "category" : "categories"}</p>
            {cats.map((c) => (
              <div key={anchor("c", c.id)} className="mb-2">
                <a href={`#${anchor("c", c.id)}`} className="flex items-center gap-2 rounded-lg px-2 py-1 font-medium hover:bg-neutral-100">
                  <span className={cn("size-2 shrink-0 rounded-full", DOTS[c.hue])} /><span className="min-w-0 flex-1 truncate" title={c.name}>{c.name.split(" > ").slice(-2).join(" › ")}</span>
                  <span className="tabular-nums text-muted">{c.entries.length}</span>
                </a>
                {c.entries.length <= 12 && c.entries.map((e) => (
                  <a key={e.id} href={`#${anchor("e", e.id)}`} className="block truncate rounded-lg py-0.5 pl-6 pr-2 text-xs text-neutral-600 hover:bg-neutral-100 hover:text-ink" title={e.title}>{e.title}</a>
                ))}
              </div>
            ))}
          </nav>
          <div className="min-w-0 space-y-8">
            {cats.length === 0 && <p className="text-sm text-muted">Nothing matches “{find}”.</p>}
            {cats.map((c) => (
              <section key={anchor("c", c.id)} id={anchor("c", c.id)} className="scroll-mt-4">
                <div className="mb-3 flex flex-wrap items-center gap-2">
                  <span className={cn("size-3 rounded-full", DOTS[c.hue])} />
                  <h2 className="text-lg font-semibold tracking-tight">{c.name}</h2>
                  <span className="text-sm text-muted">{c.entries.length} {c.entries.length === 1 ? "entry" : "entries"}</span>
                  {c.links === 0 && <Badge tone="orange">Not linked to KB Curation</Badge>}
                </div>
                <div className="space-y-3">
                  {c.entries.map((e) => <Entry key={e.id} bot={bot} e={e} hue={HUES[c.hue]} onSaved={q.reload} />)}
                </div>
              </section>
            ))}
          </div>
        </div>
      )}
    </Page>
  );
}

function Entry({ bot, e, hue, onSaved }: { bot: string; e: CbDocEntry; hue: string; onSaved: () => void }) {
  const toast = useToast();
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(e.title);
  const [text, setText] = useState(e.content);
  const [busy, setBusy] = useState(false);
  const dirty = title.trim() !== e.title || text.trim() !== e.content;
  const save = async () => {
    setBusy(true);
    try {
      await api(`/api/chatbots/${bot}/chatbot/entries/${e.id}/text`, { method: "PUT", body: { title, content: text } });
      toast("Saved. Next: the release check, then publish.");
      setEditing(false);
      onSaved();
      setTimeout(onSaved, 8000);              // pick up the headings and lists KB Curation adds in the background
    } catch (err) { toast((err as Error).message, true); } finally { setBusy(false); }
  };
  return (
    <article id={anchor("e", e.id)} className="scroll-mt-4 rounded-2xl border border-l-4 border-line bg-white p-5" style={{ borderLeftColor: hue }}>
      <div className="mb-3 flex flex-wrap items-start gap-2">
        {editing ? <input className={cn(inputCls, "flex-1 font-medium")} value={title} onChange={(ev) => setTitle(ev.target.value)} aria-label="Title" />
          : <h3 className="min-w-0 flex-1 text-[15px] font-semibold">{e.title}</h3>}
        {!editing && e.kind && <Link href={`/${bot}/chatbot/entry/${e.id}`}><Badge tone="amber">Change in review</Badge></Link>}
        {!editing && e.article?.number && <Link href={`/${bot}/chatbot/entry/${e.id}`} className="font-mono text-xs text-muted hover:text-ink" title="Follows this KB Curation article">{e.article.number}</Link>}
        {editing ? (
          <>
            <Button size="sm" disabled={busy} onClick={() => { setEditing(false); setTitle(e.title); setText(e.content); }}><X className="size-3.5" /> Cancel</Button>
            <Button size="sm" variant="primary" busy={busy} disabled={!dirty || !text.trim()} onClick={save}><Check className="size-3.5" /> Save</Button>
          </>
        ) : <Button size="sm" onClick={() => { setTitle(e.title); setText(e.content); setEditing(true); }}><Pencil className="size-3.5" /> Edit</Button>}
      </div>
      {editing ? (
        <>
          <textarea className={cn(inputCls, "h-auto min-h-[260px] py-2 font-mono text-[13px] leading-relaxed")} rows={Math.min(30, Math.max(8, text.split("\n").length + 1))}
            value={text} onChange={(ev) => setText(ev.target.value)} aria-label="Entry text" />
          <p className="mt-1.5 text-xs text-muted">Type or paste it in any shape: when you save, KB Curation puts it into the KB format (“## ” headings, “- ” bullets, “1. ” steps, “a | b” table rows) without changing a word.</p>
        </>
      ) : <Rich content={e.content} />}
    </article>
  );
}
