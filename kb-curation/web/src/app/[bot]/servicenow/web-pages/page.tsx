"use client";
import { Globe, Loader2, Plus, Search, X } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";
import { api, useApi } from "@/lib/api";
import { runs, useMe } from "@/lib/me";
import type { SnCategory, SnLink } from "@/lib/sn";
import { useBot } from "@/components/shell";
import { Badge, Button, Card, Empty, ErrorNote, inputCls, Label, Loading, Modal, Page, PageHeader, paged, Pager, Tabs, useToast } from "@/components/ui";
import { useUrlState } from "@/lib/url-state";
import { ago, cn, dateTime, plural, shortUrl } from "@/lib/utils";

// const DAY = 24 * 3600 * 1000;   // used by the old layout, kept below
// const SCHEDULES = [{ value: "6", label: "6 hours" }, { value: "12", label: "12 hours" }, { value: "24", label: "Day" }, { value: "168", label: "Week" }, { value: "", label: "Only when I check" }];
type Group = { url: string; links: SnLink[] };   // one web page = every link with its address, lowest id first
const title = (g: Group) => g.links.find((l) => l.label)?.label || g.links[0].title || shortUrl(g.url);
const busy = (g: Group) => g.links.some((l) => l.status === "checking" || l.status === "pending");
const failed = (g: Group) => g.links.some((l) => l.error);   // the error stays set while a re-check runs
/** The earliest (Math.min) or newest (Math.max) of some dates, as an ISO string. */
const latest = (dates: (string | null)[], pick: (...n: number[]) => number) => {
  const t = dates.filter((d): d is string => !!d).map((d) => new Date(d).getTime());
  return t.length ? new Date(pick(...t)).toISOString() : null;
};

export default function SnWebPagesPage() {
  const bot = useBot();
  const toast = useToast();
  const [q, setQ] = useState("");
  const [tab, setTab] = useUrlState<"pages" | "categories">("view", "pages");
  const [pageNo, setPageNo] = useState(1);
  const [adding, setAdding] = useState<Group | "new" | null>(null);   // a group = add categories to that page
  const [moving, setMoving] = useState<Group | null>(null);
  const [removing, setRemoving] = useState<Group | null>(null);
  const links = useApi<SnLink[]>(`/api/chatbots/${bot}/servicenow/links`, 10000);
  const cats = useApi<{ categories: SnCategory[] }>(`/api/chatbots/${bot}/servicenow/categories`);
  const admin = runs(useMe().data, bot);   // everyone sees the pages; admins and the KB owner change them
  const error = links.error || cats.error;

  const groups = useMemo(() => {
    const m = new Map<string, SnLink[]>();
    for (const l of [...(links.data ?? [])].sort((a, b) => a.id - b.id)) m.set(l.url, [...(m.get(l.url) ?? []), l]);
    // pages that can't be read first, then by name
    return [...m].map(([url, ls]) => ({ url, links: ls })).sort((a, b) => Number(!failed(a)) - Number(!failed(b)) || title(a).localeCompare(title(b)));
  }, [links.data]);
  const next = latest((links.data ?? []).map((l) => l.next_run_at), Math.min);
  const ql = q.toLowerCase().trim();
  const shown = groups.filter((g) => !ql || [title(g), g.url, ...g.links.map((l) => l.category ?? "")].some((s) => s.toLowerCase().includes(ql)));
  const pg = paged(shown, pageNo, PAGE_SIZE);
  const lastPull = latest((links.data ?? []).map((l) => l.last_checked_at), Math.max);
  const broken = groups.filter(failed).length;
  const waitingAll = (links.data ?? []).reduce((n, l) => n + (l.waiting ?? 0), 0);

  const call = async (fn: () => Promise<unknown>, done?: string) => {
    try {
      await fn();
      if (done) toast(done);
    } catch (e) { toast((e as Error).message, true); } finally { links.reload(); }
  };
  const del = (ids: number[]) => Promise.all(ids.map((id) => api(`/api/servicenow/links/${id}`, { method: "DELETE" })));

  return (
    <Page wide>
      <PageHeader title="Web pages" description="TTU pages are checked every hour, on the hour; pages on other sites once a day. When one changes, the AI suggests updates to the articles it is linked to."
        actions={admin && cats.data?.categories.length ? <Button variant="primary" onClick={() => setAdding("new")}><Plus className="size-3.5" /> Add a web page</Button> : null} />
      {error && <ErrorNote>{error}</ErrorNote>}
      {!links.data || !cats.data ? (!error && <Loading />) : cats.data.categories.length === 0 ? (
        <Card><Empty icon={<Globe className="size-5" />} title="Nothing imported yet">Web pages can be added once the knowledge base is imported.</Empty></Card>
      ) : groups.length === 0 ? (
        <Card><Empty icon={<Globe className="size-5" />} title="No web pages yet" action={admin && <Button variant="primary" onClick={() => setAdding("new")}><Plus className="size-3.5" /> Add a web page</Button>}>Add the pages your articles are based on.</Empty></Card>
      ) : (
        <>
          {/* when everything was last pulled, at a glance */}
          <div className="mb-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Fact tone="blue" label="Last pulled" value={ago(lastPull)} sub={lastPull ? dateTime(lastPull) : "Not pulled yet"} />
            <Fact tone="neutral" label="Next pull" value={next ? ago(next) : "—"} sub={next ? dateTime(next) : "No schedule"} />
            <Fact tone={broken ? "orange" : "green"} label="Pages that can be read" value={`${groups.length - broken} of ${groups.length}`} sub={broken ? `${plural(broken, "page")} can't be read` : "All readable"} />
            <Fact tone={waitingAll ? "violet" : "neutral"} label="New suggestions from pages" value={String(waitingAll)} sub={waitingAll ? "Waiting in To do" : "Nothing new"} href={waitingAll ? `/${bot}/servicenow` : undefined} />
          </div>
          <div className="mb-3 flex flex-wrap items-center gap-3">
            <Tabs value={tab} onChange={(v) => { setTab(v); setPageNo(1); }} items={[{ value: "pages", label: "Web pages", count: groups.length }, { value: "categories", label: "By category", count: cats.data.categories.filter((c) => c.open).length }]} />
            <div className="relative w-72">
              <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-neutral-400" />
              <input className={cn(inputCls, "pl-9")} placeholder="Find a page or category" value={q} onChange={(e) => { setQ(e.target.value); setPageNo(1); }} />
            </div>
          </div>
          {tab === "categories" ? <ByCategory bot={bot} cats={cats.data.categories} q={ql} /> : <>
          <Card className="overflow-x-auto">
            <table className="w-full text-left text-[13px]">
              <thead className="border-b border-line bg-subtle text-xs text-muted">
                <tr>{["Page", "Categories", "Last checked", "Last changed", "Status", ""].map((h) => <th key={h} className="px-4 py-2.5 font-medium first:pl-5">{h}</th>)}</tr>
              </thead>
              <tbody className="divide-y divide-line">
                {pg.rows.map((g) => {
                  const waiting = g.links.reduce((n, l) => n + (l.waiting ?? 0), 0);
                  const err = g.links.find((l) => l.error)?.error;
                  const checked = latest(g.links.map((l) => l.last_checked_at), Math.max);
                  const changed = latest(g.links.map((l) => l.last_changed_at), Math.max);
                  const change = g.links.map((l) => l.last_change).filter((c) => !!c).sort((a, b) => b!.id - a!.id)[0];   // events sit on the link that was checked
                  return (
                    <tr key={g.url} className={cn("align-top", err && "bg-orange-50/40")}>
                      <td className="max-w-64 py-3 pl-5 pr-4">
                        <p className="truncate font-medium">{title(g)}</p>
                        <p className="truncate text-xs text-muted">{shortUrl(g.url)}</p>
                      </td>
                      <td className="px-4 py-3"><Chips g={g} admin={admin} call={call} del={del} onAdd={() => setAdding(g)} /></td>
                      <td className="whitespace-nowrap px-4 py-3 text-muted" title={checked ? dateTime(checked) : undefined}>{ago(checked)}</td>
                      <td className="whitespace-nowrap px-4 py-3 text-muted" title={changed ? dateTime(changed) : undefined}>
                        {!changed ? "—" : change ? <Link href={`/${bot}/servicenow/changes?event=${change.id}`} className="text-brand-dark underline decoration-brand/30 hover:decoration-brand">{ago(changed)}</Link> : ago(changed)}
                        {change && <span className="tabular-nums"> · <span className="text-emerald-700">+{change.added}</span> <span className="text-red-600">−{change.removed}</span> lines</span>}
                      </td>
                      <td className="px-4 py-3">
                        {busy(g) ? <Badge tone="blue"><Loader2 className="size-3 animate-spin" /> Checking…</Badge>
                          : err ? <><Badge tone="orange">Can&apos;t be read</Badge><p className="mt-1 max-w-56 text-xs text-orange-700">{err}</p></>
                          : <Badge tone="green">OK</Badge>}
                        {waiting > 0 && <Link href={`/${bot}/servicenow`} className="mt-1 block"><Badge tone="violet">{plural(waiting, "new suggestion")} in To do</Badge></Link>}
                      </td>
                      <td className="px-4 py-3">
                        <div className="flex flex-wrap justify-end gap-1.5">
                          <Button size="sm" disabled={busy(g)} onClick={() => call(() => api(`/api/servicenow/links/${g.links[0].id}/check`, { body: { audit: false } }), "Checking the page now.")}>Check now</Button>
                          <a href={g.url} target="_blank" rel="noreferrer"><Button size="sm" variant="ghost">Open page ↗</Button></a>
                          {admin && err && <Button size="sm" onClick={() => setMoving(g)}>Change address</Button>}
                          {admin && <Button size="sm" variant="ghost" className="text-orange-600" onClick={() => setRemoving(g)}>Remove</Button>}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {shown.length === 0 && <p className="px-5 py-8 text-center text-sm text-muted">No page matches.</p>}
          </Card>
          <Pager page={pg.page} pages={pg.pages} total={shown.length} size={PAGE_SIZE} onPage={setPageNo} noun="web page" />
          </>}
        </>
      )}
      {adding && <AddPage bot={bot} cats={cats.data?.categories ?? []} group={adding === "new" ? null : adding} onClose={() => setAdding(null)} onDone={() => { setAdding(null); links.reload(); }} />}
      {moving && <ChangeAddress bot={bot} g={moving} del={del} onClose={() => setMoving(null)} onDone={() => { setMoving(null); links.reload(); }} />}
      {removing && (
        <Modal title="Remove this web page?" onClose={() => setRemoving(null)} footer={<><Button onClick={() => setRemoving(null)}>Cancel</Button><Button variant="danger" onClick={() => { const g = removing; setRemoving(null); call(() => del(g.links.map((l) => l.id)), "Web page removed"); }}>Remove</Button></>}>
          <p className="text-sm text-muted">{shortUrl(removing.url)} will no longer be checked for {plural(removing.links.length, "category", "categories")}. Articles already made from it stay as they are.</p>
        </Modal>
      )}
    </Page>
  );
}

type Call = (fn: () => Promise<unknown>, done?: string) => Promise<void>;
const PAGE_SIZE = 12;
const FACT = { blue: "border-blue-200 bg-blue-50/60", green: "border-emerald-200 bg-emerald-50/60", orange: "border-orange-200 bg-orange-50/70", violet: "border-violet-200 bg-violet-50/60", neutral: "border-line bg-white" } as const;

function Fact({ label, value, sub, tone, href }: { label: string; value: string; sub: string; tone: keyof typeof FACT; href?: string }) {
  const body = <><p className="text-xs text-muted">{label}</p><p className="mt-0.5 text-lg font-semibold">{value}</p><p className="text-xs text-muted">{sub}</p></>;
  const cls = cn("block rounded-2xl border px-4 py-3", FACT[tone]);
  return href ? <Link href={href} className={cn(cls, "hover:shadow-sm")}>{body}</Link> : <div className={cls}>{body}</div>;
}

type Feed = "own" | "parent" | "none";
/** Every category with the web page that keeps it current: its own, one it gets from a parent category, or none. */
function ByCategory({ bot, cats, q }: { bot: string; cats: SnCategory[]; q: string }) {
  const [show, setShow] = useState<"all" | Feed>("all");
  const [withArticles, setWithArticles] = useState(true);
  const [pageNo, setPageNo] = useState(1);
  const rows = useMemo(() => {
    const by = new Map(cats.map((c) => [c.id, c]));
    return cats.filter((c) => c.open).map((c) => {
      let from: SnCategory | undefined = c;
      while (from && from.links.length === 0) from = from.parent_id ? by.get(from.parent_id) : undefined;
      const feed: Feed = c.links.length ? "own" : from ? "parent" : "none";
      const pages = from?.links ?? [];
      return { c, feed, from, pages, pulled: latest(pages.map((l) => l.last_checked_at), Math.max), changed: latest(pages.map((l) => l.last_changed_at), Math.max) };
    });
  }, [cats]);
  const base = rows.filter((r) => (!withArticles || r.c.total > 0) && (!q || r.c.path.toLowerCase().includes(q) || r.pages.some((l) => l.url.toLowerCase().includes(q))));
  const count = (f: Feed) => base.filter((r) => r.feed === f).length;
  const shown = base.filter((r) => show === "all" || r.feed === show);
  const pg = paged(shown, pageNo, 15);
  const pick = (v: "all" | Feed) => { setShow(v); setPageNo(1); };
  return (
    <>
      <div className="mb-3 flex flex-wrap items-center gap-2 text-[13px]">
        {([["all", "All", base.length, "bg-ink text-white"], ["own", "Has its own page", count("own"), "bg-emerald-600 text-white"],
           ["parent", "Uses a parent's page", count("parent"), "bg-blue-600 text-white"], ["none", "No web page", count("none"), "bg-orange-500 text-white"]] as const).map(([v, l, n, on]) => (
          <button key={v} onClick={() => pick(v)} aria-pressed={show === v}
            className={cn("rounded-full px-3 py-1 font-medium transition-colors", show === v ? on : "bg-neutral-100 text-neutral-700 hover:bg-neutral-200")}>{l} <span className="tabular-nums opacity-80">{n}</span></button>
        ))}
        <label className="ml-auto flex items-center gap-1.5 text-xs text-muted"><input type="checkbox" checked={withArticles} onChange={(e) => { setWithArticles(e.target.checked); setPageNo(1); }} /> Only categories with articles</label>
      </div>
      <Card className="overflow-x-auto">
        <table className="w-full text-left text-[13px]">
          <thead className="border-b border-line bg-subtle text-xs text-muted">
            <tr>{["Category", "Articles", "Fetched from", "Last pulled", "Last changed"].map((h) => <th key={h} className="px-4 py-2.5 font-medium first:pl-5">{h}</th>)}</tr>
          </thead>
          <tbody className="divide-y divide-line">
            {pg.rows.map(({ c, feed, from, pages, pulled, changed }) => (
              <tr key={c.id} className={cn("align-top", feed === "none" && "bg-orange-50/40")}>
                <td className="max-w-80 py-3 pl-5 pr-4">
                  <p className="flex items-center gap-2 font-medium"><span className={cn("size-2 shrink-0 rounded-full", feed === "own" ? "bg-emerald-500" : feed === "parent" ? "bg-blue-500" : "bg-orange-400")} />{c.name}</p>
                  {c.path !== c.name && <p className="truncate pl-4 text-xs text-muted" title={c.path}>{c.path.split(" > ").slice(0, -1).join(" › ")}</p>}
                </td>
                <td className="whitespace-nowrap px-4 py-3 tabular-nums">
                  <Link href={`/${bot}/servicenow/kb?category=${c.id}`} className="hover:underline">{c.published} published</Link>
                  {c.waiting > 0 && <span className="ml-1.5 text-xs text-brand">· {c.waiting} in To do</span>}
                </td>
                <td className="px-4 py-3">
                  {feed === "none" ? <Badge tone="orange">No web page</Badge> : (
                    <div className="space-y-1">
                      {feed === "parent" && <p className="text-xs text-blue-700">From “{from!.name}”</p>}
                      {pages.map((l) => <a key={l.id} href={l.url} target="_blank" rel="noreferrer" className="block max-w-72 truncate text-neutral-700 underline decoration-neutral-300 hover:text-ink" title={l.url}>{l.label || l.title || shortUrl(l.url)}</a>)}
                    </div>
                  )}
                </td>
                <td className="whitespace-nowrap px-4 py-3 text-muted" title={pulled ? dateTime(pulled) : undefined}>{feed === "none" ? "—" : ago(pulled)}</td>
                <td className="whitespace-nowrap px-4 py-3 text-muted" title={changed ? dateTime(changed) : undefined}>{changed ? ago(changed) : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {shown.length === 0 && <p className="px-5 py-8 text-center text-sm text-muted">No category matches.</p>}
      </Card>
      <Pager page={pg.page} pages={pg.pages} total={shown.length} size={15} onPage={setPageNo} noun="category" many="categories" />
    </>
  );
}

function Chips({ g, admin, call, del, onAdd }: { g: Group; admin: boolean; call: Call; del: (ids: number[]) => Promise<unknown>; onAdd: () => void }) {
  return (
    <div className="mt-1.5 flex flex-wrap gap-1.5">
      {g.links.map((l) => (
        <span key={l.id} className="inline-flex items-center gap-1 rounded-full bg-neutral-100 py-0.5 pl-2.5 pr-1 text-xs">
          {l.category?.split(" > ").slice(-2).join(" › ") ?? "?"}
          {/* the last category is removed with Remove, which asks first */}
          {admin && g.links.length > 1 && <button aria-label={`Remove ${l.category}`} onClick={() => call(() => del([l.id]), "Category removed")} className="rounded-full p-0.5 text-neutral-400 hover:bg-neutral-200 hover:text-ink"><X className="size-3" /></button>}
        </span>
      ))}
      {admin && <button onClick={onAdd} className="rounded-full border border-dashed border-line px-2.5 py-0.5 text-xs text-muted hover:text-ink">+ Category</button>}
    </div>
  );
}

/* Replaced by the table above (row buttons instead of the ⋯ menu); kept, not called.
function Row({ g, admin, call, del, onAdd, onRemove }: { g: Group; admin: boolean; call: Call; del: (ids: number[]) => Promise<unknown>; onAdd: () => void; onRemove: () => void }) {
  return (
    <div className="flex items-start gap-3 px-4 py-3">
      <div className="min-w-0 flex-1">
        <p className="flex items-center gap-1.5 truncate text-[13px] font-medium">{busy(g) && <Loader2 className="size-3.5 animate-spin text-blue-600" />}{title(g)}</p>
        <p className="truncate text-xs text-muted">{shortUrl(g.url)}</p>
        <Chips g={g} admin={admin} call={call} del={del} onAdd={onAdd} />
      </div>
      <Menu g={g} admin={admin} call={call} onRemove={onRemove} />
    </div>
  );
}

function Menu({ g, admin, call, onRemove }: { g: Group; admin: boolean; call: Call; onRemove: () => void }) {
  const first = g.links[0];
  const item = "block w-full rounded-lg px-2.5 py-1.5 text-left hover:bg-neutral-100 disabled:opacity-40";
  const check = (audit: boolean) => call(() => api(`/api/servicenow/links/${first.id}/check`, { body: { audit } }),
    audit ? "The AI is comparing the articles with the page. Its suggestions appear in To do." : "Checking the page now.");
  return (
    <details className="relative">
      <summary aria-label="More" className="flex h-8 cursor-pointer list-none items-center rounded-[10px] px-2 hover:bg-neutral-100"><MoreHorizontal className="size-4" /></summary>
      <div className="absolute right-0 z-30 mt-1 w-60 rounded-xl border border-line bg-white p-1 text-[13px] shadow-lg">
        <button disabled={busy(g)} onClick={() => check(false)} className={item}>Check now</button>
        <button disabled={busy(g) || !first.last_checked_at} onClick={() => check(true)} className={item}>Compare with the articles</button>
        {admin && <label className="flex items-center gap-2 whitespace-nowrap px-2.5 py-1.5">Check every
          <select className="h-7 flex-1 rounded-lg border border-line bg-white px-1 text-xs" value={String(first.schedule_hours ?? "")}
            onChange={(e) => { const v = e.target.value; call(() => Promise.all(g.links.map((l) => api(`/api/servicenow/links/${l.id}`, { method: "PATCH", body: { set_schedule: true, schedule_hours: v ? Number(v) : null } }))), "Schedule saved"); }}>
            {SCHEDULES.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
            {!SCHEDULES.some((s) => s.value === String(first.schedule_hours ?? "")) && <option value={String(first.schedule_hours)}>{first.schedule_hours} hours</option>}
          </select>
        </label>}
        <a href={g.url} target="_blank" rel="noreferrer" className={item}>Open page ↗</a>
        {admin && <button onClick={onRemove} className={cn(item, "text-orange-600")}>Remove</button>}
      </div>
    </details>
  );
}

*/

/** Adds one link per ticked category: for a new page (group = null) or for more categories of an existing one. */
function AddPage({ bot, cats, group, onClose, onDone }: { bot: string; cats: SnCategory[]; group: Group | null; onClose: () => void; onDone: () => void }) {
  const toast = useToast();
  const [url, setUrl] = useState(group?.url ?? "");
  const [q, setQ] = useState("");
  const [showEmpty, setShowEmpty] = useState(false);
  const [picked, setPicked] = useState<number[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const have = new Set(group?.links.map((l) => l.category_id));
  const ql = q.toLowerCase().trim();
  const list = cats.filter((c) => c.open && !have.has(c.id) && (showEmpty || c.total > 0 || picked.includes(c.id)) && (!ql || c.path.toLowerCase().includes(ql)));
  const save = async () => {
    setBusy(true);
    setErr("");
    let n = 0;
    try {
      for (const id of picked) {
        await api(`/api/chatbots/${bot}/servicenow/links`, { body: { category_id: id, url } });
        n++;
      }
      toast(group ? "Category added" : "Web page added. Reading it now.");
      onDone();
    } catch (e) {
      setErr(`${(e as Error).message}${n ? ` (${plural(n, "category", "categories")} added before this)` : ""}`);
      setPicked(picked.slice(n));
    } finally { setBusy(false); }
  };
  return (
    <Modal title={group ? `Add categories to ${shortUrl(group.url)}` : "Add a web page"} width="max-w-lg" onClose={onClose}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} disabled={!url.trim() || !picked.length} onClick={save}>Add</Button></>}>
      {!group && (
        <>
          <Label>Web address</Label>
          <input autoFocus className={inputCls} placeholder="https://www.depts.ttu.edu/…" value={url} onChange={(e) => setUrl(e.target.value)} />
          <div className="h-3" />
        </>
      )}
      <Label>Categories it keeps up to date</Label>
      <input autoFocus={!!group} className={inputCls} placeholder="Find a category" value={q} onChange={(e) => setQ(e.target.value)} />
      <div className="mt-2 max-h-64 overflow-y-auto rounded-xl border border-line">
        {list.map((c) => (
          <label key={c.id} className="flex items-center gap-2 px-3 py-1.5 text-[13px] hover:bg-subtle">
            <input type="checkbox" checked={picked.includes(c.id)} onChange={(e) => setPicked(e.target.checked ? [...picked, c.id] : picked.filter((x) => x !== c.id))} />
            <span className="min-w-0 flex-1 truncate">{c.path}</span>
            <span className="text-xs text-muted">{c.total || ""}</span>
          </label>
        ))}
        {list.length === 0 && <p className="px-3 py-4 text-center text-[13px] text-muted">No category matches.</p>}
      </div>
      <label className="mt-2 flex items-center gap-2 text-[13px] text-neutral-600"><input type="checkbox" checked={showEmpty} onChange={(e) => setShowEmpty(e.target.checked)} /> Show empty categories</label>
      {err && <p className="mt-3 text-sm text-orange-600">{err}</p>}
    </Modal>
  );
}

/** A new address = add it to the same categories, then remove the old links. */
function ChangeAddress({ bot, g, del, onClose, onDone }: { bot: string; g: Group; del: (ids: number[]) => Promise<unknown>; onClose: () => void; onDone: () => void }) {
  const toast = useToast();
  const [url, setUrl] = useState(g.url);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const save = async () => {
    setBusy(true);
    setErr("");
    try {
      for (const l of g.links) await api(`/api/chatbots/${bot}/servicenow/links`, { body: { category_id: l.category_id, url, article_id: l.article_id, label: l.label, set_schedule: true, schedule_hours: l.schedule_hours } });
      await del(g.links.map((l) => l.id));   // only once every new link exists, so a failure loses nothing
      toast("Address changed. Reading the page now.");
      onDone();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  return (
    <Modal title="Change the address" width="max-w-lg" onClose={onClose}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} disabled={!url.trim() || url.trim() === g.url} onClick={save}>Save</Button></>}>
      <Label>New web address</Label>
      <input autoFocus className={inputCls} value={url} onChange={(e) => setUrl(e.target.value)} />
      <p className="mt-2 text-xs text-muted">The page stays on its {plural(g.links.length, "category", "categories")}. The first read only records the new page.</p>
      {err && <p className="mt-3 text-sm text-orange-600">{err}</p>}
    </Modal>
  );
}
