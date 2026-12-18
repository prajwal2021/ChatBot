"use client";
import { BookOpenCheck, Download, FileText, FileUp, Link2, RefreshCw, Rocket, Search } from "lucide-react";
import Link from "next/link";
import { useRef, useState } from "react";
import { API, api, useApi } from "@/lib/api";
import type { CbCategories, CbEntry, CbOverview } from "@/lib/cb";
import { useUrlState } from "@/lib/url-state";
import { useBot } from "@/components/shell";
import { Badge, Button, Card, Empty, ErrorNote, inputCls, Loading, Page, PageHeader, paged, Pager, useToast } from "@/components/ui";
import { ago, cn } from "@/lib/utils";

type Direct = {
  total: number; chars: number; external: number; internal: number; categories: { name: string; entries: number }[];
  entries: { id: number; number: string | null; title: string; category: string; state: string; internal: boolean; chars: number; excerpt: string }[];
  release: { number: number; at: string; by: string } | null;
  state: { feed_on: boolean; feed_ready: boolean; is_admin: boolean };
};

export default function ChatbotKbPage() {
  const bot = useBot();
  const feed = useApi<{ direct: boolean }>(`/api/chatbots/${bot}/chatbot/feed`);
  if (feed.error) return <Page wide><ErrorNote>{feed.error}</ErrorNote></Page>;
  if (!feed.data) return <Page wide><Loading /></Page>;
  return feed.data.direct ? <DirectKb /> : <OwnKb />;
}

/** A chatbot that reads the knowledge base itself: its chatbot KB is the latest release, shown here as the chatbot got it. */
function DirectKb() {
  const bot = useBot();
  const toast = useToast();
  const [cat, setCat] = useUrlState<string>("category", "");
  const [q, setQ] = useUrlState<string>("q", "");
  const [pageNo, setPageNo] = useState(1);
  const [busy, setBusy] = useState(false);
  const [audience, setAudience] = useUrlState<string>("audience", "external");
  const all = useApi<Direct>(`/api/chatbots/${bot}/chatbot/direct?audience=${audience}`);
  const list = useApi<Direct>(`/api/chatbots/${bot}/chatbot/direct?audience=${audience}&category=${encodeURIComponent(cat)}&q=${encodeURIComponent(q.trim())}`);
  const d = all.data;
  const flip = async () => {
    if (!d) return;
    const on = !d.state.feed_on;
    if (!on && !window.confirm("Turn the live chatbot off this knowledge base? It keeps what it last loaded and stops taking new releases.")) return;
    setBusy(true);
    try {
      await api(`/api/chatbots/${bot}/chatbot/feed`, { method: "PUT", body: { on } });
      toast(on ? "The live chatbot now takes each new release" : "The live chatbot no longer takes new releases");
      all.reload();
    } catch (e) { toast((e as Error).message, true); } finally { setBusy(false); }
  };
  const rows = list.data?.entries ?? [];
  const pg = paged(rows, pageNo, 20);
  return (
    <Page wide>
      <PageHeader title="Chatbot knowledge base" description="What the live chatbot answers from. This chatbot reads the knowledge base itself: every published article in the latest release, with no separate review."
        actions={d?.release && (
          <div className="flex flex-wrap justify-end gap-2">
            <a href={`${API}/api/chatbots/${bot}/chatbot/direct/document`}><Button variant="primary"><Download className="size-4" /> Download as the chatbot reads it</Button></a>
            {d.state.is_admin && <Link href={`/${bot}/servicenow/publish`}><Button><Rocket className="size-4" /> Release</Button></Link>}
          </div>
        )} />
      {(all.error || list.error) && <ErrorNote>{all.error || list.error}</ErrorNote>}
      {!d ? (!all.error && <Loading />) : !d.release ? (
        <Card>
          <Empty icon={<BookOpenCheck className="size-5" />} title="Nothing released yet"
            action={d.state.is_admin ? <Link href={`/${bot}/servicenow/publish`}><Button variant="primary"><Rocket className="size-4" /> Go to Release</Button></Link> : undefined}>
            The chatbot answers from the latest release. Cut the first release and its published articles show up here.
          </Empty>
        </Card>
      ) : (
        <>
          <div className="mb-4 grid gap-3 sm:grid-cols-4">
            {[["Entries", d.total.toLocaleString()], ["Categories", d.categories.length], ["From release", `Version ${d.release.number}`],
              ["Live chatbot", d.state.feed_on ? "On" : "Off"]].map(([l, n]) => (
              <div key={l as string} className="rounded-2xl border border-line bg-white px-4 py-3">
                <p className="text-xs text-muted">{l}</p><p className="mt-0.5 text-xl font-semibold tabular-nums">{n}</p>
              </div>
            ))}
          </div>
          <div className={cn("mb-4 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl border px-4 py-2.5 text-[13px]", d.state.feed_on ? "border-blue-200 bg-blue-50/60 text-blue-950" : "border-orange-200 bg-orange-50 text-orange-900")}>
            <FileText className="size-4 shrink-0" />
            <span>{d.state.feed_on ? <>The live chatbot answers from release {d.release.number}, cut {ago(d.release.at)}. Each new release reaches it within a few minutes.</>
              : <>The live chatbot is not taking releases. It keeps what it last loaded until this is turned on.</>}</span>
            {d.state.is_admin && <button onClick={flip} disabled={busy} className="ml-auto text-xs font-medium underline disabled:opacity-50">{busy ? "Saving…" : d.state.feed_on ? "Turn off" : "Turn on"}</button>}
          </div>
          <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-[280px_minmax(0,1fr)]">
            <Card className="p-2">
              <button onClick={() => { setCat(""); setPageNo(1); }} className={cn("flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-[13px] font-medium", !cat ? "bg-ink text-white" : "hover:bg-neutral-100")}>
                All <span className="tabular-nums opacity-70">{d.total}</span>
              </button>
              {d.categories.map((c) => (
                <button key={c.name} onClick={() => { setCat(c.name); setPageNo(1); }} title={c.name}
                  className={cn("mt-0.5 flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-[13px]", cat === c.name ? "bg-ink text-white" : "hover:bg-neutral-100")}>
                  <span className="min-w-0 flex-1 truncate">{c.name.split(" > ").slice(-2).join(" › ")}</span>
                  <span className="shrink-0 tabular-nums opacity-70">{c.entries}</span>
                </button>
              ))}
            </Card>
            <div className="min-w-0">
              <div className="mb-3 flex items-center gap-2">
                <div className="relative flex-1">
                  <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-neutral-400" />
                  <input className={cn(inputCls, "pl-9")} placeholder="Search the chatbot KB" value={q} onChange={(e) => { setQ(e.target.value); setPageNo(1); }} />
                </div>
                <div role="group" aria-label="Audience" className="flex h-9 shrink-0 items-center rounded-[10px] border border-line bg-white p-0.5 text-[13px] font-medium">
                  {([["external", `External (${d.external})`], ["internal", `Internal only (${d.internal})`], ["all", "Everything"]] as const).map(([v, l]) => (
                    <button key={v} onClick={() => { setAudience(v); setCat(""); setPageNo(1); }} className={cn("h-full rounded-lg px-3 transition-colors", audience === v ? "bg-ink text-white" : "text-neutral-600 hover:bg-neutral-100")}>{l}</button>
                  ))}
                </div>
              </div>
              {audience !== "external" && <p className="mb-3 rounded-xl border border-orange-200 bg-orange-50 px-4 py-2 text-[13px] text-orange-900">Internal only articles are in the release but are never given to the chatbot.</p>}
              {!list.data ? <Loading /> : rows.length === 0 ? (
                <Card><Empty icon={<Search className="size-5" />} title="No entries">{q ? "Try another search." : "Nothing in this category."}</Empty></Card>
              ) : (
                <>
                  <Card className="divide-y divide-line">
                    {pg.rows.map((e) => (
                      <Link key={e.id} href={`/${bot}/servicenow/article/${e.id}`} className="block px-5 py-4 hover:bg-subtle">
                        <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
                          {e.title}
                          {e.state !== "Published" && <Badge tone="amber">{e.state}</Badge>}
                          {e.internal && <Badge tone="orange">Internal only, not given to the chatbot</Badge>}
                        </p>
                        <p className="mt-0.5 text-xs text-muted">{e.category} · {e.number ?? "No number"} · {e.chars.toLocaleString()} characters</p>
                        <p className="mt-1.5 line-clamp-2 text-[13px] text-neutral-600">{e.excerpt}</p>
                      </Link>
                    ))}
                  </Card>
                  <Pager page={pg.page} pages={pg.pages} total={rows.length} size={20} onPage={setPageNo} noun="entry" many="entries" />
                </>
              )}
            </div>
          </div>
        </>
      )}
    </Page>
  );
}

function OwnKb() {
  const bot = useBot();
  const toast = useToast();
  const [cat, setCat] = useUrlState<string>("category", "");
  const [q, setQ] = useUrlState<string>("q", "");
  const o = useApi<CbOverview>(`/api/chatbots/${bot}/chatbot/overview`);
  const cats = useApi<CbCategories>(`/api/chatbots/${bot}/chatbot/categories`);
  const list = useApi<CbEntry[]>(`/api/chatbots/${bot}/chatbot/entries?view=kb${cat ? `&category_id=${cat}` : ""}${q.trim() ? `&q=${encodeURIComponent(q.trim())}` : ""}`);
  const file = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<"" | "load" | "sync" | "doc">("");
  const [pageNo, setPageNo] = useState(1);
  const d = o.data;
  const reload = () => { o.reload(); cats.reload(); list.reload(); };

  const load = async (f: File, replace: boolean) => {
    setBusy("load");
    try {
      const r = await fetch(`${API}/api/chatbots/${bot}/chatbot/import${replace ? "?replace=true" : ""}`, { method: "POST", body: f, credentials: "include",
        headers: { "Content-Type": "application/octet-stream" } });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : `Could not load the document (${r.status})`);
      toast(`Loaded ${j.entries} entries in ${j.categories} categories; ${j.matched} follow a KB Curation article`);
      setCat("");
      reload();
    } catch (e) { toast((e as Error).message, true); } finally { setBusy(""); if (file.current) file.current.value = ""; }
  };
  const sync = async () => {
    setBusy("sync");
    try {
      const r = await api<{ checked: number; proposals: number }>(`/api/chatbots/${bot}/chatbot/sync`, { body: {} });
      toast(r.proposals ? `${r.proposals} ${r.proposals === 1 ? "change" : "changes"} to review` : `Checked ${r.checked} articles. The chatbot KB is in step.`);
      reload();
    } catch (e) { toast((e as Error).message, true); } finally { setBusy(""); }
  };
  const checkDoc = async () => {
    setBusy("doc");
    try {
      const r = await api<{ ok: boolean; changed: boolean; error?: string; stats?: Record<string, number | null> }>(`/api/chatbots/${bot}/chatbot/check-document`, { body: {} });
      if (!r.ok) toast(r.error ?? "The document could not be read", true);
      else toast(r.changed ? `The document changed: ${Object.entries(r.stats ?? {}).filter(([k, v]) => v && k !== "version").map(([k, v]) => `${v} ${k}`).join(", ")}. Published as version ${r.stats?.version ?? "?"}.` : "The document has not changed.");
      reload();
    } catch (e) { toast((e as Error).message, true); } finally { setBusy(""); }
  };
  const pick = (replace: boolean) => {
    if (replace && !window.confirm("Start the chatbot KB over from a new document? Its entries, categories and links are replaced. Published versions are kept.")) return;
    if (file.current) { file.current.dataset.replace = replace ? "1" : ""; file.current.click(); }
  };

  const empty = d && d.entries === 0 && d.waiting === 0 && !d.imported;
  return (
    <Page wide>
      <PageHeader title="Chatbot knowledge base" description="What the chatbot answers from, by category. It follows KB Curation: a change published there shows up here for review."
        actions={d && !empty && (
          <div className="flex flex-wrap justify-end gap-2">
            <Link href={`/${bot}/chatbot/all`}><Button variant="primary"><FileText className="size-4" /> View on one page</Button></Link>
            <Button onClick={sync} busy={busy === "sync"}><RefreshCw className="size-4" /> Check against KB Curation</Button>
            {d.is_admin && <Button onClick={() => pick(true)} busy={busy === "load"}><FileUp className="size-4" /> Load a new document</Button>}
          </div>
        )} />
      <input ref={file} type="file" accept=".docx" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; if (f) load(f, e.target.dataset.replace === "1"); }} />
      {(o.error || list.error) && <ErrorNote>{o.error || list.error}</ErrorNote>}
      {!d ? (!o.error && <Loading />) : empty ? (
        <Card>
          <Empty icon={<BookOpenCheck className="size-5" />} title="The chatbot KB is empty"
            action={d.is_admin ? <Button variant="primary" onClick={() => pick(false)} busy={busy === "load"}><FileUp className="size-4" /> Load the chatbot&apos;s Word document</Button> : undefined}>
            {d.is_admin ? "Load the Word document the chatbot uses today. Each \"If asked questions about …\" block becomes an entry, filed under a category and linked to KB Curation automatically."
              : "An admin or the owner of this knowledge base needs to load the chatbot's Word document first."}
          </Empty>
        </Card>
      ) : (
        <>
          <div className="mb-4 grid gap-3 sm:grid-cols-4">
            {[["Entries", d.entries, null], ["Follow a KB Curation article", d.follows_article, null],
              ["Waiting for review", d.waiting, `/${bot}/chatbot/review`], ["Not published yet", d.unpublished, `/${bot}/chatbot/checks`]].map(([l, n, href]) => {
              const body = <><p className="text-xs text-muted">{l}</p><p className="mt-0.5 text-xl font-semibold tabular-nums">{n}</p></>;
              return href ? <Link key={l as string} href={href as string} className="rounded-2xl border border-line bg-white px-4 py-3 hover:border-neutral-300">{body}</Link>
                : <div key={l as string} className="rounded-2xl border border-line bg-white px-4 py-3">{body}</div>;
            })}
          </div>
          {d.source.configured && (
            <div className={cn("mb-4 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl border px-4 py-2.5 text-[13px]", d.source.error ? "border-orange-200 bg-orange-50 text-orange-900" : "border-blue-200 bg-blue-50/60 text-blue-950")}>
              <FileText className="size-4 shrink-0" />
              <span>{d.source.error ? <>The chatbot&apos;s Word document could not be read: {d.source.error}</>
                : <>The chatbot&apos;s Word document is checked every {d.source.watch_minutes} minutes. A change there comes straight in and is published, with no review.</>}</span>
              <span className="text-xs opacity-80">Last checked {ago(d.source.checked_at)}{d.source.changed_at && <> · last change {ago(d.source.changed_at)}</>}</span>
              {d.is_admin && <button onClick={checkDoc} disabled={busy !== ""} className="ml-auto text-xs font-medium underline disabled:opacity-50">{busy === "doc" ? "Checking…" : "Check now"}</button>}
            </div>
          )}
          <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-[280px_minmax(0,1fr)]">
            <Card className="p-2">
              <button onClick={() => { setCat(""); setPageNo(1); }} className={cn("flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-[13px] font-medium", !cat ? "bg-ink text-white" : "hover:bg-neutral-100")}>
                All <span className="tabular-nums opacity-70">{d.entries}</span>
              </button>
              {cats.data?.categories.map((c) => (
                <button key={c.id} onClick={() => { setCat(String(c.id)); setPageNo(1); }} title={c.links.length ? `Follows: ${c.links.map((l) => l.path).join("; ")}` : "Not linked to KB Curation"}
                  className={cn("mt-0.5 flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-[13px]", cat === String(c.id) ? "bg-ink text-white" : "hover:bg-neutral-100")}>
                  <span className="min-w-0 flex-1 truncate">{c.name.split(" > ").slice(-2).join(" › ")}</span>
                  {c.waiting > 0 && <span className="rounded-full bg-brand px-1.5 text-[11px] font-semibold text-white">{c.waiting}</span>}
                  {c.links.length === 0 && <span className={cn("size-1.5 shrink-0 rounded-full", cat === String(c.id) ? "bg-white" : "bg-orange-400")} />}
                  <span className="shrink-0 tabular-nums opacity-70">{c.entries}</span>
                </button>
              ))}
              <Link href={`/${bot}/chatbot/links`} className="mt-2 flex items-center gap-1.5 border-t border-line px-3 pb-1 pt-3 text-xs font-medium text-ink hover:underline">
                <Link2 className="size-3.5" /> Categories and links
              </Link>
            </Card>
            <div className="min-w-0">
              <div className="relative mb-3">
                <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-neutral-400" />
                <input className={cn(inputCls, "pl-9")} placeholder="Search the chatbot KB" value={q} onChange={(e) => { setQ(e.target.value); setPageNo(1); }} />
              </div>
              {!list.data ? <Loading /> : list.data.length === 0 ? (
                <Card><Empty icon={<Search className="size-5" />} title="No entries">{q ? "Try another search." : "Nothing in this category yet."}</Empty></Card>
              ) : (
                <>
                <Card className="divide-y divide-line">
                  {paged(list.data, pageNo, 20).rows.map((e) => (
                    <Link key={e.id} href={`/${bot}/chatbot/entry/${e.id}`} className="block px-5 py-4 hover:bg-subtle">
                      <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
                        {e.title}
                        {e.kind && <Badge tone="amber">Change in review</Badge>}
                        {e.article?.internal && <Badge tone="orange">Internal only in KB Curation</Badge>}
                      </p>
                      <p className="mt-0.5 text-xs text-muted">
                        {e.category}{e.article ? <> · Follows {e.article.number ?? "an article"}</> : <> · Not linked to an article</>}
                      </p>
                      <p className="mt-1.5 line-clamp-2 text-[13px] text-neutral-600">{e.excerpt}</p>
                    </Link>
                  ))}
                </Card>
                <Pager page={paged(list.data, pageNo, 20).page} pages={paged(list.data, pageNo, 20).pages} total={list.data.length} size={20} onPage={setPageNo} noun="entry" many="entries" />
                </>
              )}
            </div>
          </div>
        </>
      )}
    </Page>
  );
}
