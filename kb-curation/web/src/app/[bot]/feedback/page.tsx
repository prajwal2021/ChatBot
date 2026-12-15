"use client";
import { Check, EyeOff, ExternalLink, Inbox, Lock, Mail, MessageSquare, Phone, RotateCcw, Search, ThumbsDown } from "lucide-react";
import Link from "next/link";
import { Suspense, useState } from "react";
import { useBot } from "@/components/shell";
import { Badge, Button, Card, Drawer, Empty, ErrorNote, inputCls, Loading, Page, PageHeader, Pager, Tabs, useToast } from "@/components/ui";
import { api, useApi } from "@/lib/api";
import { spBase } from "@/lib/support";
import { useUrlState } from "@/lib/url-state";
import { ago, cn, dateTime } from "@/lib/utils";

type Kind = "comment" | "feedback" | "request";
type Item = {
  id: number; ref: string; kind: Kind; status: "open" | "addressed"; hidden: boolean; seen: boolean; name: string; email: string; phone: string;
  topic: string; subject: string; body: string; created_at: string; updated_at: string; addressed_by: string | null; addressed_at: string | null;
  article: { id: number; title: string; number: string | null; shown?: boolean } | null; replies: number;
};
type Detail = Item & { thread: { id: number; author: string; body: string; public: boolean; from_visitor: boolean; created_at: string }[] };
type Box = { items: Item[]; total: number; page: number; pages: number; counts: { open: number; addressed: number; hidden: number; kinds: Record<Kind, number> }; support_on: boolean };

const KIND: Record<Kind, { label: string; many: string; tone: "blue" | "amber" | "violet"; icon: typeof Inbox; says: string }> = {
  comment: { label: "Comment", many: "Comments", tone: "blue", icon: MessageSquare, says: "Public on the article. Your reply shows under it." },
  feedback: { label: "Not helpful", many: "Not helpful", tone: "amber", icon: ThumbsDown, says: "Only the team sees this. Replies are notes for the team." },
  request: { label: "Request", many: "Requests", tone: "violet", icon: Inbox, says: "From the help form. Your reply shows on the visitor's private request page." },
};

export default function FeedbackPage() {
  return <Suspense><Inner /></Suspense>;
}

/** What visitors of the public support site sent: comments, "not helpful" feedback and help requests. SMEs answer
 *  and mark them addressed here. */
function Inner() {
  const bot = useBot();
  const [status, setStatus] = useUrlState<"open" | "addressed" | "hidden" | "all">("status", "open");
  const [kind, setKind] = useUrlState<Kind | "">("kind", "");
  const [article] = useUrlState("article", "");
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const [openId, setOpenId] = useState<number | null>(null);
  const url = `/api/chatbots/${bot}/feedback?status=${status}&page=${page}${kind ? `&kind=${kind}` : ""}${article ? `&article_id=${article}` : ""}${query ? `&q=${encodeURIComponent(query)}` : ""}`;
  const box = useApi<Box>(url, 20000);
  const b = box.data;

  return (
    <Page>
      <PageHeader title="Feedback" description="What visitors of the public support site sent: questions and comments on articles, why an article wasn't helpful, and help requests. Answer them and mark them addressed."
        actions={<Link href={spBase(bot)} target="_blank" className="inline-flex h-9 items-center gap-1.5 rounded-[10px] border border-line bg-white px-3.5 text-sm hover:bg-subtle">Open the support site <ExternalLink className="size-3.5" /></Link>} />

      {b && !b.support_on && (
        <Card className="mb-5 px-5 py-3 text-[13px]">The support site is off for this knowledge base, so visitors can&apos;t send anything new. <Link href={`/${bot}/support-site`} className="text-brand hover:underline">Support site settings</Link></Card>
      )}

      <div className="flex flex-wrap items-center gap-3">
        <Tabs value={status} onChange={(v) => { setStatus(v); setPage(1); }} items={[
          { value: "open", label: "Open", count: b?.counts.open }, { value: "addressed", label: "Addressed", count: b?.counts.addressed },
          { value: "hidden", label: "Hidden", count: b?.counts.hidden }, { value: "all", label: "All" }]} />
        <div className="flex flex-wrap gap-1.5">
          <Chip on={!kind} onClick={() => { setKind(""); setPage(1); }}>Everything</Chip>
          {(Object.keys(KIND) as Kind[]).map((k) => (
            <Chip key={k} on={kind === k} onClick={() => { setKind(k); setPage(1); }}>{KIND[k].many} <span className="tabular-nums opacity-70">{b?.counts.kinds[k] ?? ""}</span></Chip>
          ))}
        </div>
        <form className="relative ml-auto w-full sm:w-64" onSubmit={(e) => { e.preventDefault(); setQuery(q.trim()); setPage(1); }}>
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-neutral-400" />
          <input className={cn(inputCls, "pl-9")} placeholder="Search name, email, text, ref" value={q} onChange={(e) => setQ(e.target.value)} />
        </form>
      </div>
      {article && <p className="mt-3 text-[13px] text-muted">Showing one article&apos;s feedback. <Link href={`/${bot}/feedback`} className="text-brand hover:underline">Show all</Link></p>}

      <div className="mt-4">
        {box.error ? <ErrorNote>{box.error}</ErrorNote> : !b ? <Loading /> : b.items.length === 0 ? (
          <Card><Empty icon={<Inbox className="size-5" />} title={status === "open" ? "Nothing waiting" : "Nothing here"}>
            {status === "open" ? "New comments, feedback and requests from the support site show up here." : "Try another tab or filter."}
          </Empty></Card>
        ) : (
          <Card className="divide-y divide-line overflow-hidden">
            {b.items.map((i) => {
              const K = KIND[i.kind];
              return (
                <button key={i.id} onClick={() => setOpenId(i.id)} className="flex w-full items-start gap-3 px-5 py-3.5 text-left hover:bg-subtle/70">
                  <span className={cn("mt-1 size-2 shrink-0 rounded-full", !i.seen && i.status === "open" ? "bg-brand" : "bg-transparent")} title={!i.seen ? "Not opened yet" : undefined} />
                  <span className="min-w-0 flex-1">
                    <span className="flex flex-wrap items-center gap-2">
                      <Badge tone={K.tone}><K.icon className="size-3" /> {K.label}</Badge>
                      {i.status === "addressed" && <Badge tone="green">Addressed</Badge>}
                      {i.hidden && <Badge><EyeOff className="size-3" /> Hidden</Badge>}
                      <span className={cn("truncate text-[14px]", !i.seen && i.status === "open" ? "font-semibold" : "font-medium")}>
                        {i.kind === "request" ? i.subject : i.kind === "feedback" ? i.topic : i.body.slice(0, 120)}
                      </span>
                    </span>
                    <span className="mt-1 block truncate text-[13px] text-muted">
                      {i.name}{i.article ? ` · ${i.article.title}` : i.topic && i.kind === "request" ? ` · ${i.topic}` : ""}
                      {i.kind === "feedback" && i.body ? ` · “${i.body.slice(0, 90)}”` : ""}
                    </span>
                  </span>
                  <span className="shrink-0 text-right text-xs text-muted">
                    <span className="block">{ago(i.updated_at)}</span>
                    {i.replies > 0 && <span className="block">{i.replies} {i.replies === 1 ? "reply" : "replies"}</span>}
                  </span>
                </button>
              );
            })}
          </Card>
        )}
        {b && <div className="mt-3"><Pager page={b.page} pages={b.pages} total={b.total} size={30} onPage={setPage} noun="item" /></div>}
      </div>

      {openId != null && <ItemDrawer bot={bot} id={openId} onClose={() => setOpenId(null)} onChange={box.reload} />}
    </Page>
  );
}

function Chip({ on, onClick, children }: { on: boolean; onClick: () => void; children: React.ReactNode }) {
  return <button onClick={onClick} className={cn("rounded-full border px-3 py-1 text-[13px]", on ? "border-ink bg-ink text-white" : "border-line bg-white text-neutral-600 hover:text-ink")}>{children}</button>;
}

function ItemDrawer({ bot, id, onClose, onChange }: { bot: string; id: number; onClose: () => void; onChange: () => void }) {
  const toast = useToast();
  const { data: d, error, setData } = useApi<Detail>(`/api/chatbots/${bot}/feedback/${id}`);
  const [text, setText] = useState("");
  const [note, setNote] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);

  async function call(what: string, path: string, body: unknown, done: string) {
    setBusy(what);
    try {
      setData(await api<Detail>(`/api/chatbots/${bot}/feedback/${id}/${path}`, { body }));
      onChange();
      toast(done);
      if (what.startsWith("reply")) setText("");
    } catch (e) {
      toast(e instanceof Error ? e.message : "Couldn't do that", true);
    } finally {
      setBusy(null);
    }
  }

  if (error) return <Drawer title="Feedback" onClose={onClose}><ErrorNote>{error}</ErrorNote></Drawer>;
  if (!d) return <Drawer title="Feedback" onClose={onClose}><Loading /></Drawer>;
  const K = KIND[d.kind];
  const canPublic = d.kind !== "feedback";
  const isPublic = canPublic && !note;
  return (
    <Drawer title={d.kind === "request" ? d.subject : d.kind === "feedback" ? `Not helpful: ${d.topic}` : `Comment from ${d.name}`}
      subtitle={<span className="flex flex-wrap items-center gap-2"><span className="font-mono">{d.ref}</span> · {K.label} · {dateTime(d.created_at)}</span>}
      onClose={onClose}>
      <div className="space-y-5 text-[14px]">
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone={K.tone}><K.icon className="size-3" /> {K.label}</Badge>
          <Badge tone={d.status === "addressed" ? "green" : "amber"} dot>{d.status === "addressed" ? `Addressed${d.addressed_by ? ` by ${d.addressed_by}` : ""}` : "Open"}</Badge>
          {d.hidden && <Badge><EyeOff className="size-3" /> Hidden from the article</Badge>}
        </div>
        <p className="text-[13px] text-muted">{K.says}</p>

        <div className="grid gap-2 rounded-xl border border-line px-4 py-3 text-[13px] sm:grid-cols-2">
          <p><span className="text-muted">From</span> <span className="font-medium">{d.name}</span></p>
          {d.email && <p className="flex items-center gap-1.5"><Mail className="size-3.5 text-muted" /><a href={`mailto:${d.email}?subject=${encodeURIComponent(`Re: ${d.subject || d.ref}`)}`} className="text-brand hover:underline">{d.email}</a></p>}
          {d.phone && <p className="flex items-center gap-1.5"><Phone className="size-3.5 text-muted" /><a href={`tel:${d.phone}`} className="hover:underline">{d.phone}</a></p>}
          {d.kind === "request" && d.topic && <p><span className="text-muted">Topic</span> {d.topic}</p>}
          {d.topic === "From the chatbot" && (
            <p className="rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-900">
              From the chatbot: the visitor isn&apos;t signed in or verified. Don&apos;t share a student&apos;s records, grades or account details in a reply;
              point them to the office or a signed-in channel instead. ID numbers they typed are already masked.
            </p>
          )}
          {d.article && (
            <p className="sm:col-span-2">
              <span className="text-muted">Article</span>{" "}
              <Link href={`/${bot}/servicenow/article/${d.article.id}`} className="font-medium text-brand hover:underline">{d.article.title}</Link>
              {d.article.shown && <> · <Link href={`${spBase(bot)}/article/${d.article.id}`} target="_blank" className="inline-flex items-center gap-1 text-muted hover:text-ink">on the support site <ExternalLink className="size-3" /></Link></>}
            </p>
          )}
        </div>

        <div className="space-y-3">
          <Msg who={d.name} when={d.created_at} body={d.body || "(no comment)"} visitor />
          {d.thread.map((r) => <Msg key={r.id} who={r.author} when={r.created_at} body={r.body} visitor={r.from_visitor} note={!r.public} />)}
        </div>

        <div className="space-y-2 rounded-xl border border-line p-3">
          <textarea className={cn(inputCls, "h-28 py-2")} maxLength={6000} value={text} onChange={(e) => setText(e.target.value)}
            placeholder={isPublic ? (d.kind === "comment" ? "Answer publicly on the article…" : "Reply to the visitor…") : "A note for the team (the visitor doesn't see it)…"} />
          <div className="flex flex-wrap items-center gap-2">
            {canPublic ? (
              <label className="flex items-center gap-1.5 text-[13px] text-neutral-600">
                <input type="checkbox" checked={note} onChange={(e) => setNote(e.target.checked)} /> <Lock className="size-3" /> Team note only
              </label>
            ) : <span className="flex items-center gap-1.5 text-[13px] text-muted"><Lock className="size-3" /> Replies here are team notes</span>}
            <span className="flex-1" />
            <Button size="sm" busy={busy === "reply"} disabled={!text.trim()} onClick={() => call("reply", "reply", { body: text, public: isPublic }, isPublic ? "Reply posted" : "Note added")}>
              {isPublic ? "Reply" : "Add note"}
            </Button>
            {d.status === "open" && (
              <Button size="sm" variant="primary" busy={busy === "reply-done"} disabled={!text.trim()}
                onClick={() => call("reply-done", "reply", { body: text, public: isPublic, addressed: true }, "Replied and marked addressed")}>
                <Check className="size-3.5" /> {isPublic ? "Reply and mark addressed" : "Add note and mark addressed"}
              </Button>
            )}
          </div>
        </div>

        <div className="flex flex-wrap gap-2 border-t border-line pt-4">
          {d.status === "open"
            ? <Button size="sm" busy={busy === "status"} onClick={() => call("status", "status", { status: "addressed" }, "Marked addressed")}><Check className="size-3.5" /> Mark addressed</Button>
            : <Button size="sm" busy={busy === "status"} onClick={() => call("status", "status", { status: "open" }, "Opened again")}><RotateCcw className="size-3.5" /> Open again</Button>}
          {d.kind === "comment" && (
            <Button size="sm" variant={d.hidden ? "secondary" : "danger"} busy={busy === "hide"} onClick={() => call("hide", "hide", { hidden: !d.hidden }, d.hidden ? "Shown on the article again" : "Hidden from the article")}>
              <EyeOff className="size-3.5" /> {d.hidden ? "Show on the article again" : "Hide from the article"}
            </Button>
          )}
        </div>
      </div>
    </Drawer>
  );
}

function Msg({ who, when, body, visitor, note }: { who: string; when: string; body: string; visitor?: boolean; note?: boolean }) {
  return (
    <div className={cn("rounded-xl px-4 py-3", visitor ? "bg-subtle" : note ? "border border-dashed border-amber-300 bg-amber-50/60" : "border-l-2 border-brand bg-brand-soft/50")}>
      <p className="flex flex-wrap items-center gap-2 text-[13px]">
        <span className="font-medium">{who}</span>
        {!visitor && <span className="text-xs text-muted">{note ? "Team note" : "Team reply"}</span>}
        <span className="text-xs text-muted" title={dateTime(when)}>{ago(when)}</span>
      </p>
      <p className="mt-1 whitespace-pre-wrap leading-relaxed text-neutral-800">{body}</p>
    </div>
  );
}
