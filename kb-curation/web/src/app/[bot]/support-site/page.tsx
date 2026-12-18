"use client";
import { ExternalLink, Eye, Lock, Search } from "lucide-react";
import Link from "next/link";
import { Suspense, useMemo, useState } from "react";
import { useBot } from "@/components/shell";
import { Badge, Button, Card, Empty, ErrorNote, inputCls, Loading, Page, PageHeader, Switch, Tabs, useToast } from "@/components/ui";
import { api, useApi } from "@/lib/api";
import { runs, useMe } from "@/lib/me";
import { spBase } from "@/lib/support";
import { cn } from "@/lib/utils";

type Row = { id: number; number: string | null; title: string; status: string; sn_state: string | null; internal: boolean; ticked: boolean; visible: boolean; category: string | null; views: number };
type List = { support_on: boolean; total: number; shown: number; categories: { id: number; path: string }[]; articles: Row[] };

const SN_STATE: Record<string, string> = { published: "Published in ServiceNow", review: "In review in ServiceNow", draft: "Draft in ServiceNow", pending_retirement: "Retiring in ServiceNow" };

export default function SupportSitePage() {
  return <Suspense><Inner /></Suspense>;
}

/** Choose what the public support site shows: nothing is public until it is ticked here (or on the article). */
function Inner() {
  const bot = useBot();
  const toast = useToast();
  const [shown, setShown] = useState<"" | "yes" | "no">("");
  const [cat, setCat] = useState("");
  const [q, setQ] = useState("");
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState<string | null>(null);
  const me = useMe();
  const list = useApi<List>(`/api/chatbots/${bot}/support/articles?shown=${shown}${cat ? `&category=${cat}` : ""}`);
  const rows = useMemo(() => {
    const w = q.trim().toLowerCase();
    return (list.data?.articles ?? []).filter((r) => !w || r.title.toLowerCase().includes(w) || (r.number ?? "").toLowerCase().includes(w));
  }, [list.data, q]);
  const pickable = rows.filter((r) => !r.internal);
  const all = pickable.length > 0 && pickable.every((r) => picked.has(r.id));

  async function setSite(on: boolean) {
    try {
      await api(`/api/chatbots/${bot}/support`, { method: "PUT", body: { on } });
      list.reload();
      toast(on ? "The support site is on" : "The support site is off");
    } catch (e) {
      toast(e instanceof Error ? e.message : "Couldn't change that", true);
    }
  }
  async function mark(ids: number[], on: boolean, what: string) {
    setBusy(what);
    try {
      const r = await api<{ changed: number }>(`/api/chatbots/${bot}/support/articles`, { body: { ids, shown: on } });
      toast(`${r.changed} ${r.changed === 1 ? "article" : "articles"} ${on ? "shown on" : "taken off"} the support site`);
      setPicked(new Set());
      list.reload();
    } catch (e) {
      toast(e instanceof Error ? e.message : "Couldn't change that", true);
    } finally {
      setBusy(null);
    }
  }

  const d = list.data;
  return (
    <Page>
      <PageHeader title="Support site" description="The public help site for parents, students and staff. Only articles ticked here are public, and only while they are published and not Internal only."
        actions={d?.support_on ? <Link href={spBase(bot)} target="_blank" className="inline-flex h-9 items-center gap-1.5 rounded-[10px] border border-line bg-white px-3.5 text-sm hover:bg-subtle">Open the support site <ExternalLink className="size-3.5" /></Link> : null} />

      {d && (
        <Card className="mb-5 flex flex-wrap items-center gap-x-8 gap-y-3 px-5 py-4">
          {runs(me.data, bot)
            ? <Switch on={d.support_on} onChange={setSite} label={d.support_on ? "The support site is on" : "The support site is off"}
                hint={d.support_on ? "Visitors can read ticked articles, comment and send requests." : "Visitors see \"not available\". Tick articles first, then turn it on."} />
            : <p className="text-[13px]"><b>{d.support_on ? "The support site is on." : "The support site is off."}</b> <span className="text-muted">An admin or the owner of this knowledge base turns it on or off.</span></p>}
          <p className="text-[13px] text-muted"><b className="text-ink tabular-nums">{d.shown}</b> of {d.total} published articles are shown{cat || shown ? " (in this view)" : ""}.</p>
          <Link href={`/${bot}/feedback`} className="text-[13px] text-brand hover:underline">Feedback from visitors →</Link>
        </Card>
      )}

      <div className="flex flex-wrap items-center gap-3">
        <Tabs value={shown} onChange={(v) => { setShown(v); setPicked(new Set()); }} items={[{ value: "", label: "All published" }, { value: "yes", label: "Shown" }, { value: "no", label: "Not shown" }]} />
        <select className={cn(inputCls, "w-auto max-w-72")} value={cat} onChange={(e) => { setCat(e.target.value); setPicked(new Set()); }}>
          <option value="">All categories</option>
          {d?.categories.map((c) => <option key={c.id} value={c.id}>{c.path}</option>)}
        </select>
        <div className="relative ml-auto w-full sm:w-64">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-neutral-400" />
          <input className={cn(inputCls, "pl-9")} placeholder="Filter by title or KB number" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
      </div>

      <div className="mt-4">
        {list.error ? <ErrorNote>{list.error}</ErrorNote> : !d ? <Loading /> : rows.length === 0 ? (
          <Card><Empty title="No articles here">Published articles show up here, ready to be ticked.</Empty></Card>
        ) : (
          <Card className="overflow-hidden">
            <div className="flex flex-wrap items-center gap-3 border-b border-line bg-subtle/60 px-5 py-2.5 text-[13px]">
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={all} onChange={() => setPicked(all ? new Set() : new Set(pickable.map((r) => r.id)))} />
                {picked.size ? `${picked.size} selected` : `Select all ${pickable.length}`}
              </label>
              <span className="flex-1" />
              <Button size="sm" disabled={!picked.size} busy={busy === "show"} onClick={() => mark([...picked], true, "show")}><Eye className="size-3.5" /> Show on the site</Button>
              <Button size="sm" variant="ghost" disabled={!picked.size} busy={busy === "hide"} onClick={() => mark([...picked], false, "hide")}>Take off the site</Button>
            </div>
            <ul className="divide-y divide-line">
              {rows.map((r) => (
                <li key={r.id} className="flex items-center gap-3 px-5 py-2.5">
                  <input type="checkbox" aria-label={`Select ${r.title}`} disabled={r.internal} checked={picked.has(r.id)}
                    onChange={() => setPicked((p) => { const n = new Set(p); if (n.has(r.id)) n.delete(r.id); else n.add(r.id); return n; })} />
                  <span className="min-w-0 flex-1">
                    <Link href={`/${bot}/servicenow/article/${r.id}`} className="block truncate text-[14px] font-medium hover:underline">{r.title}</Link>
                    <span className="mt-0.5 flex flex-wrap items-center gap-x-2 text-xs text-muted">
                      {r.number && <span className="font-mono">{r.number}</span>}
                      {r.category && <span className="truncate">{r.category}</span>}
                      {r.sn_state && <span className={cn(r.sn_state !== "published" && "text-amber-700")}>{SN_STATE[r.sn_state] ?? r.sn_state}</span>}
                      {r.status === "pending_retirement" && <span className="text-amber-700">Pending retirement here</span>}
                      {r.ticked && <span>{r.views} {r.views === 1 ? "view" : "views"}</span>}
                    </span>
                  </span>
                  {r.internal ? <Badge><Lock className="size-3" /> Internal only</Badge>
                    : r.visible ? <Badge tone="green" dot>Shown</Badge> : <Badge tone="outline">Not shown</Badge>}
                  {!r.internal && (
                    <Button size="sm" variant="ghost" busy={busy === `one-${r.id}`} onClick={() => mark([r.id], !r.ticked, `one-${r.id}`)}>{r.ticked ? "Take off" : "Show"}</Button>
                  )}
                </li>
              ))}
            </ul>
          </Card>
        )}
      </div>
    </Page>
  );
}
