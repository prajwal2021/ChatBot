"use client";
import { ArrowLeft, Check, ExternalLink, Pencil, X } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { api, useApi } from "@/lib/api";
import { CB_HISTORY, CB_KIND, type CbArticle, type CbCategories, type CbEntryDetail } from "@/lib/cb";
import { useBot } from "@/components/shell";
import { Rich } from "@/components/rich";
import { useTrySubject } from "@/components/try-chat";
import { WordDiff } from "@/components/word-diff";
import { Badge, Button, Card, ErrorNote, inputCls, Loading, Page, SnStateBadge, Tabs, useToast } from "@/components/ui";
import { cn, dateTime } from "@/lib/utils";

type View = "changes" | "new" | "old" | "article";
const LABELS = {
  update: { yes: "Approve update", no: "Turn down", done: "Updated in the chatbot KB", not: "Update turned down" },
  new: { yes: "Add to the chatbot KB", no: "Don't add", done: "Added to the chatbot KB", not: "Not added" },
  remove: { yes: "Remove from the chatbot KB", no: "Keep it", done: "Removed from the chatbot KB", not: "Kept. It no longer follows the article." },
} as const;

export default function ChatbotEntryPage() {
  const { id } = useParams<{ id: string }>();
  return <Entry key={id} id={id} />;   // a fresh screen per entry: tabs and the edit box start over
}

function Entry({ id }: { id: string }) {
  const bot = useBot();
  const router = useRouter();
  const toast = useToast();
  const q = useApi<CbEntryDetail>(`/api/chatbots/${bot}/chatbot/entries/${id}`);
  const cats = useApi<CbCategories>(`/api/chatbots/${bot}/chatbot/categories`);
  const [view, setView] = useState<View>("changes");
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState("");
  const [linking, setLinking] = useState(false);
  const [find, setFind] = useState("");
  const found = useApi<CbArticle[]>(linking ? `/api/chatbots/${bot}/chatbot/articles?q=${encodeURIComponent(find)}` : null);
  const e = q.data;
  useTrySubject(e ? { entryId: e.id, title: e.title } : null);   // Try in chatbot checks answers against this entry

  const act = async (action: "approve" | "reject") => {
    if (!e?.kind) return;
    setBusy(action);
    try {
      await api(`/api/chatbots/${bot}/chatbot/entries/${id}/${action}`, { body: {} });
      toast(LABELS[e.kind][action === "approve" ? "done" : "not"]);
      if (e.next_id) router.push(`/${bot}/chatbot/entry/${e.next_id}`); else router.push(`/${bot}/chatbot/review`);
    } catch (err) { toast((err as Error).message, true); } finally { setBusy(""); }
  };
  const patch = async (body: Record<string, unknown>, done: string) => {
    setBusy("save");
    try {
      await api(`/api/chatbots/${bot}/chatbot/entries/${id}`, { method: "PATCH", body });
      toast(done);
      setEditing(false);
      setLinking(false);
      q.reload();
    } catch (err) { toast((err as Error).message, true); } finally { setBusy(""); }
  };

  const saveText = async () => {
    setBusy("save");
    try {
      await api(`/api/chatbots/${bot}/chatbot/entries/${id}/text`, { method: "PUT", body: { title, content: text } });
      toast("Saved. Next: the release check, then publish.");
      setEditing(false);
      q.reload();
    } catch (err) { toast((err as Error).message, true); } finally { setBusy(""); }
  };

  if (q.error) return <Page><ErrorNote>{q.error}</ErrorNote></Page>;
  if (!e) return <Page><Loading /></Page>;
  const k = e.kind ? CB_KIND[e.kind] : null;
  const proposed = e.proposed?.content ?? "";
  const tabs: { value: View; label: string }[] = e.kind === "update"
    ? [{ value: "changes", label: "Show changes" }, { value: "new", label: "New text" }, { value: "old", label: "Current text" },
       ...(e.article_diff ? [{ value: "article" as View, label: "What changed in KB Curation" }] : [])]
    : [];
  return (
    <Page wide>
      <Link href={e.kind ? `/${bot}/chatbot/review` : `/${bot}/chatbot`} className="mb-3 inline-flex items-center gap-1.5 text-[13px] text-muted hover:text-ink">
        <ArrowLeft className="size-4" /> {e.kind ? "Chatbot review" : "Chatbot knowledge base"}
      </Link>
      <div className="grid grid-cols-[minmax(0,1fr)_300px] items-start gap-6">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-semibold tracking-tight">{e.kind === "update" && e.proposed?.title ? e.proposed.title : e.title}</h1>
            {k && <Badge tone={k.tone}>{k.label} in review</Badge>}
            {e.status === "removed" && <Badge>Removed</Badge>}
            {e.status === "declined" && <Badge>Not added</Badge>}
          </div>
          <p className="mt-1 text-[13px] text-muted">{e.category ?? "No category"} · Updated {dateTime(e.updated_at)}{e.reviewer && ` · Last reviewed by ${e.reviewer}`}</p>

          {e.kind && (
            <div className={cn("mt-4 rounded-xl border px-4 py-3 text-[13px]", e.kind === "remove" ? "border-orange-200 bg-orange-50 text-orange-900" : "border-violet-200 bg-violet-50/60 text-violet-950")}>
              <p className="font-medium">{e.kind === "remove" ? "Suggested: take this entry out of the chatbot KB" : e.kind === "new" ? "Suggested: add this to the chatbot KB" : "Suggested: update this entry"}</p>
              <p className="mt-0.5">{e.reason}{e.edited && " A reviewer has edited the proposed text."}</p>
            </div>
          )}

          {tabs.length > 0 && !editing && <Tabs className="mt-4" value={view} onChange={setView} items={tabs} />}
          <Card className="mt-3 p-6">
            {editing ? (
              <div className="space-y-3">
                <input className={inputCls} value={title} onChange={(ev) => setTitle(ev.target.value)} aria-label="Title" />
                <textarea className={cn(inputCls, "h-[420px] py-2 font-mono text-[13px] leading-relaxed")} value={text} onChange={(ev) => setText(ev.target.value)} aria-label="Proposed text" />
                <p className="text-xs text-muted">Type or paste it in any shape: when you save, KB Curation puts it into the KB format (“## ” headings, “- ” bullets, “1. ” steps, “a | b” table rows) without changing a word.</p>
              </div>
            ) : e.kind === "update" && view === "changes" && e.word_diff ? <WordDiff segs={e.word_diff} />
              : e.kind === "update" && view === "article" && e.article_diff ? <WordDiff segs={e.article_diff} />
              : e.kind && e.kind !== "remove" && view !== "old" ? <Rich content={proposed} />
              : <Rich content={e.content ?? ""} />}
          </Card>

          {e.kind && (
            <div className="mt-4 flex flex-wrap items-center justify-end gap-2 border-t border-line pt-4">
              {editing ? (
                <>
                  <Button onClick={() => setEditing(false)}>Cancel</Button>
                  <Button variant="primary" busy={busy === "save"} onClick={() => patch({ title, content: text }, "Proposed text saved")}>Save</Button>
                </>
              ) : (
                <>
                  {e.kind !== "remove" && <Button onClick={() => { setTitle(e.proposed?.title ?? e.title); setText(proposed); setEditing(true); }}><Pencil className="size-4" /> Edit the proposed text</Button>}
                  <Button busy={busy === "reject"} disabled={busy !== ""} onClick={() => act("reject")}><X className="size-4" /> {LABELS[e.kind].no}</Button>
                  <Button variant={e.kind === "remove" ? "danger" : "primary"} busy={busy === "approve"} disabled={busy !== ""} onClick={() => act("approve")}><Check className="size-4" /> {LABELS[e.kind].yes}</Button>
                </>
              )}
            </div>
          )}
          {!e.kind && e.status === "live" && (
            <div className="mt-4 flex flex-wrap items-center justify-end gap-2 border-t border-line pt-4">
              {editing ? (
                <>
                  <Button disabled={busy !== ""} onClick={() => setEditing(false)}>Cancel</Button>
                  <Button variant="primary" busy={busy === "save"} disabled={!text.trim() || (title.trim() === e.title && text.trim() === (e.content ?? ""))} onClick={saveText}>Save</Button>
                </>
              ) : <Button onClick={() => { setTitle(e.title); setText(e.content ?? ""); setEditing(true); }}><Pencil className="size-4" /> Edit this entry</Button>}
            </div>
          )}
        </div>

        <Card className="space-y-5 p-5 text-[13px]">
          <div>
            <p className="mb-1.5 text-xs text-muted">Category</p>
            <select className="h-9 w-full rounded-[10px] border border-line bg-white px-2.5 text-[13px]" value={e.category_id ?? ""} disabled={busy === "save"}
              onChange={(ev) => patch({ category_id: Number(ev.target.value) }, "Moved")}>
              {e.category_id === null && <option value="">No category</option>}
              {cats.data?.categories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </div>
          <div>
            <p className="mb-1.5 text-xs text-muted">Follows this KB Curation article</p>
            {e.article ? (
              <>
                <Link href={`/${bot}/servicenow/article/${e.article.id}`} className="inline-flex items-start gap-1 font-medium hover:underline">
                  {e.article.title} <ExternalLink className="mt-0.5 size-3.5 shrink-0" />
                </Link>
                <p className="mt-1.5 flex flex-wrap items-center gap-1.5">
                  {e.article.number && <span className="font-mono text-xs text-muted">{e.article.number}</span>}
                  <SnStateBadge status={e.article.status} />
                  {e.article.internal && <Badge tone="orange">Internal only</Badge>}
                </p>
                <p className="mt-1.5 text-xs text-muted">
                  {e.match === "exact" ? "Linked by its title." : e.match === "close" ? "Linked by a near-identical title." : e.match === "person" ? "Linked by a person." : "Came from this article."}
                  {" "}{e.kind ? "A change is waiting above." : e.in_step ? "In step with it." : "Not compared yet."}
                </p>
                {e.article.internal && <p className="mt-1.5 rounded-lg bg-orange-50 px-2.5 py-1.5 text-xs text-orange-800">KB Curation marks this article as staff-only. Check that the chatbot should answer from it.</p>}
              </>
            ) : <p className="text-muted">None. Changes in KB Curation don&apos;t reach this entry.</p>}
            <div className="mt-2 flex gap-3 text-xs font-medium">
              <button className="underline" onClick={() => { setLinking((v) => !v); setFind(""); }}>{e.article ? "Change" : "Link to an article"}</button>
              {e.article && <button className="underline" onClick={() => patch({ article_id: 0 }, "No longer follows an article")}>Stop following</button>}
            </div>
            {linking && (
              <div className="mt-2">
                <input className={inputCls} autoFocus placeholder="Search by title or KB number" value={find} onChange={(ev) => setFind(ev.target.value)} />
                <div className="scroll-thin mt-1 max-h-56 overflow-y-auto rounded-lg border border-line">
                  {found.data?.length === 0 && <p className="px-3 py-2 text-xs text-muted">No published article matches.</p>}
                  {found.data?.map((a) => (
                    <button key={a.id} onClick={() => patch({ article_id: a.id }, "Now follows that article")} className="block w-full border-b border-line px-3 py-2 text-left last:border-0 hover:bg-subtle">
                      <span className="block truncate font-medium">{a.title}</span>
                      <span className="block truncate text-xs text-muted">{a.number} · {a.category}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
          <div>
            <p className="mb-1.5 text-xs text-muted">History</p>
            <ul className="space-y-1.5 text-xs">
              {e.history.map((h) => (
                <li key={h.id}><span className="text-ink">{CB_HISTORY[h.action] ?? h.action}</span>{!["KB Curation", "system"].includes(h.actor) && ` by ${h.actor}`}
                  <span className="text-muted"> · {dateTime(h.created_at)}</span></li>
              ))}
            </ul>
          </div>
        </Card>
      </div>
    </Page>
  );
}
