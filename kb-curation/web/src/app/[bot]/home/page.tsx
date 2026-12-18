"use client";
import { ArrowRight, BookOpenCheck, Bot, ChartColumn, CheckCircle2, ChevronRight, Database, ExternalLink, FileText, Globe, ListChecks, MessagesSquare, Rocket } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";
import { useApi } from "@/lib/api";
import { useBot } from "@/components/shell";
import { Legend, MeterList, Pipeline, SERIES, StackedColumns, type Part } from "@/components/charts";
import { Card, ErrorNote, Loading, Page } from "@/components/ui";
import { ago, cn } from "@/lib/utils";

type Home = {
  name: string; user: string; is_admin: boolean; weeks: number; total: number; live: number;
  articles: Record<"draft" | "review" | "published" | "pending_retirement" | "retired", number>;
  todo: { total: number; kinds: Record<string, number>; oldest: { id: number; title: string; days: number }[] };
  decisions: { total: number; by_week: { week: string; published: number; sent_back: number; retired: number }[] };
  pages: { total: number; ok: number; error: number; pending: number; last_checked: string | null; next_check: string | null };
  coverage: { live: number; covered: number };
  releases: { latest: { number: number; at: string; by: string; days: number } | null; unreleased: number } | null;
  categories: { name: string; articles: number }[];
  last_import: string | null;
  chatbot: { direct?: boolean; entries: number; waiting: number; unpublished: number; version: { number: number; at: string; entries: number } | null;
    source: { configured: boolean; checked_at: string | null; changed_at: string | null; error: string | null; feed_on: boolean; feed_ready: boolean } } | null;
  recent: { id: number; summary: string; actor: string; at: string; area: string }[];
  chat_url: string | null;      // where people chat with this knowledge base's chatbot
};

const DECISIONS = [
  { key: "sent_back", label: "Sent back", color: SERIES.aqua },
  { key: "published", label: "Published", color: SERIES.blue },
  { key: "retired", label: "Retired", color: SERIES.magenta },
] as const;
const day = (s: string) => new Date(s).toLocaleDateString(undefined, { month: "short", day: "numeric", timeZone: "UTC" });
const when = (s: string | null) => (s ? new Date(s).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "—");
const hello = () => { const h = new Date().getHours(); return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening"; };

export default function HomePage() {
  const bot = useBot();
  const q = useApi<Home>(`/api/chatbots/${bot}/home`, 30000);
  return (
    <Page wide>
      {q.error && !q.data && <ErrorNote>{q.error}</ErrorNote>}
      {!q.data ? (!q.error && <Loading />) : <Body d={q.data} bot={bot} />}
    </Page>
  );
}

/** A number that links to the place where you act on it. Calm (green) at zero, coloured when something waits. */
function Tile({ href, icon, label, value, sub, accent }: { href: string; icon: ReactNode; label: string; value: number; sub: string; accent: string }) {
  const quiet = value === 0;
  return (
    <Link href={href} className="group relative overflow-hidden rounded-2xl border border-line bg-white p-5 transition-shadow hover:shadow-md">
      <span className="absolute inset-y-0 left-0 w-1.5" style={{ background: quiet ? "#00b894" : accent }} />
      <div className="flex items-center justify-between text-[13px] font-medium text-neutral-600">
        <span className="flex items-center gap-2">{icon}{label}</span>
        <ChevronRight className="size-4 text-neutral-300 transition-transform group-hover:translate-x-0.5 group-hover:text-neutral-500" />
      </div>
      <p className="mt-3 flex items-baseline gap-2">
        <span className="text-4xl font-semibold tracking-tight tabular-nums">{value.toLocaleString()}</span>
        {quiet && <CheckCircle2 className="size-5 text-emerald-600" aria-hidden />}
      </p>
      <p className="mt-1 text-xs text-muted">{sub}</p>
    </Link>
  );
}

function Step({ href, icon, tint, title, big, lines, last }: { href?: string; icon: ReactNode; tint: string; title: string; big: string; lines: ReactNode[]; last?: boolean }) {
  const inner = (
    <>
      <span className="flex size-9 items-center justify-center rounded-xl text-white" style={{ background: tint }}>{icon}</span>
      <p className="mt-3 text-xs font-medium uppercase tracking-wider text-muted">{title}</p>
      <p className="mt-0.5 text-lg font-semibold leading-tight">{big}</p>
      {lines.map((l, i) => <p key={i} className="mt-0.5 text-xs text-muted">{l}</p>)}
    </>
  );
  return (
    <div className="relative flex min-w-0 flex-1 items-stretch">
      {href ? <Link href={href} className="min-w-0 flex-1 rounded-xl p-3 transition-colors hover:bg-subtle">{inner}</Link> : <div className="min-w-0 flex-1 p-3">{inner}</div>}
      {!last && <ArrowRight className="mt-5 size-4 shrink-0 text-neutral-300 max-lg:hidden" aria-hidden />}
    </div>
  );
}

function Heading({ title, sub, href, more }: { title: string; sub?: string; href?: string; more?: string }) {
  return (
    <div className="mb-3 flex items-end justify-between gap-4">
      <div><h2 className="text-[15px] font-semibold">{title}</h2>{sub && <p className="text-xs text-muted">{sub}</p>}</div>
      {href && <Link href={href} className="shrink-0 text-xs font-medium text-neutral-600 hover:text-ink hover:underline">{more} →</Link>}
    </div>
  );
}

function Body({ d, bot }: { d: Home; bot: string }) {
  const sn = `/${bot}/servicenow`;
  const cb = d.chatbot;
  const weeks = d.decisions.by_week.map((w) => ({ key: w.week, label: day(w.week), values: { published: w.published, sent_back: w.sent_back, retired: w.retired } as Record<string, number> }));
  const totals: Part[] = DECISIONS.map((s) => ({ ...s, value: weeks.reduce((x, w) => x + (w.values[s.key] ?? 0), 0) }));
  const stages: Part[] = [
    { key: "draft", label: "Draft", value: d.articles.draft, color: SERIES.aqua },
    { key: "review", label: "In review", value: d.articles.review, color: SERIES.orange },
    { key: "published", label: "Published", value: d.articles.published, color: SERIES.blue },
    { key: "pending_retirement", label: "Pending retirement", value: d.articles.pending_retirement, color: SERIES.yellow },
    { key: "retired", label: "Retired", value: d.articles.retired, color: SERIES.magenta },
  ];
  const waitingTotal = d.todo.total + (d.releases?.unreleased ?? 0) + (cb?.waiting ?? 0) + (cb?.unpublished ?? 0);
  const topCat = Math.max(1, ...d.categories.map((c) => c.articles));
  const tiles = [
    <Tile key="todo" href={sn} icon={<ListChecks className="size-4" />} label="To do" value={d.todo.total} accent="#e5484d"
      sub={d.todo.total ? (d.todo.oldest[0] ? `Oldest has waited ${d.todo.oldest[0].days} ${d.todo.oldest[0].days === 1 ? "day" : "days"}` : "Waiting for a decision") : "Nothing is waiting for a decision"} />,
    d.releases && <Tile key="rel" href={`${sn}/publish`} icon={<Rocket className="size-4" />} label="Ready to release" value={d.releases.unreleased} accent={SERIES.blue}
      sub={d.releases.unreleased ? "Published here, not in a release yet" : d.releases.latest ? `Everything is in release ${d.releases.latest.number}` : "No release yet"} />,
    cb && !cb.direct && <Tile key="cbr" href={`/${bot}/chatbot/review`} icon={<MessagesSquare className="size-4" />} label="Chatbot review" value={cb.waiting} accent="#8e4ec6"
      sub={cb.waiting ? "Suggested changes to the chatbot KB" : "No suggested change is waiting"} />,
    cb && !cb.direct && <Tile key="cbp" href={`/${bot}/chatbot/checks`} icon={<Bot className="size-4" />} label="Chatbot KB to publish" value={cb.unpublished} accent={SERIES.orange}
      sub={cb.unpublished ? "Approved, not in a chatbot KB version yet" : cb.version ? `Everything is in version ${cb.version.number}` : "No version yet"} />,
  ].filter(Boolean);

  return (
    <div className="space-y-8">
      {/* ── hello ── */}
      <section className="overflow-hidden rounded-3xl bg-gradient-to-br from-[#1a1a1a] via-[#2a0d0d] to-[#7a0c0c] px-8 py-7 text-white">
        <p className="text-sm text-white/70">{hello()}, {d.user.split(" ")[0]}</p>
        <div className="mt-1 flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-2xl font-semibold tracking-tight">{d.name} knowledge base</h1>
          {d.chat_url && (
            <a href={d.chat_url} target="_blank" rel="noreferrer" title={d.chat_url}
              className="inline-flex items-center gap-2 rounded-xl bg-white px-3.5 py-2 text-[13px] font-medium text-ink shadow-sm hover:bg-neutral-100">
              <Bot className="size-4" /> Open the chatbot <ExternalLink className="size-3.5 text-neutral-500" />
            </a>
          )}
        </div>
        {d.chat_url && <p className="mt-1 text-xs text-white/60">Chatbot: <a href={d.chat_url} target="_blank" rel="noreferrer" className="underline hover:text-white">{d.chat_url}</a></p>}
        <p className="mt-2 max-w-2xl text-sm text-white/80">
          {waitingTotal === 0 ? "Everything is decided, released and published. Nothing needs you right now."
            : `${waitingTotal.toLocaleString()} ${waitingTotal === 1 ? "thing needs" : "things need"} a person. The cards below take you straight to them.`}
        </p>
        <dl className="mt-6 grid grid-cols-2 gap-x-8 gap-y-4 sm:grid-cols-4">
          {[
            ["Live articles", d.live.toLocaleString(), `of ${d.total.toLocaleString()} in all`],
            ["Latest release", d.releases?.latest ? `v${d.releases.latest.number}` : "—", d.releases?.latest ? ago(d.releases.latest.at) : d.releases ? "no release yet" : "admins and the KB owner see releases"],
            cb?.direct ? ["Chatbot answers from", cb.entries.toLocaleString(), "published articles in the release"]
              : ["Chatbot KB", cb?.version ? `v${cb.version.number}` : "—", cb ? `${cb.entries.toLocaleString()} entries` : "for people with the whole KB"],
            cb?.direct ? ["Live chatbot", cb.source.feed_on ? "On" : "Off", cb.source.feed_on ? "takes each new release" : "not taking releases"]
              : ["Live chatbot reads", cb ? (cb.source.feed_on ? "KB Curation" : "Word document") : "—", cb ? (cb.source.feed_on ? "the switch is on" : "the switch is off") : ""],
          ].map(([k, v, s]) => (
            <div key={k}><dt className="text-xs text-white/60">{k}</dt><dd className="mt-0.5 text-xl font-semibold">{v}</dd><dd className="text-xs text-white/60">{s}</dd></div>
          ))}
        </dl>
      </section>

      {/* ── needs you ── */}
      <section>
        <Heading title="Needs you" sub="Each number opens the place where you deal with it. Green means clear." />
        <div className={cn("grid gap-4 sm:grid-cols-2", tiles.length >= 4 ? "xl:grid-cols-4" : tiles.length === 3 ? "xl:grid-cols-3" : "")}>{tiles}</div>
      </section>

      {/* ── the flow ── */}
      <section>
        <Heading title="How the knowledge base flows" sub="From ServiceNow to the answers students get. Each step shows when it last moved." href={`${sn}/how-it-works`} more="How it works" />
        <Card className="flex flex-col gap-1 p-3 lg:flex-row">
          <Step icon={<Database className="size-4" />} tint="#5b6470" title="ServiceNow" big={d.last_import ? `Pulled ${ago(d.last_import)}` : "Not pulled yet"} lines={[`${d.total.toLocaleString()} articles brought in`]} />
          <Step href={`${sn}/web-pages`} icon={<Globe className="size-4" />} tint={SERIES.aqua} title="Web pages" big={`${d.pages.total.toLocaleString()} watched`}
            lines={[d.pages.last_checked ? `Last pulled ${ago(d.pages.last_checked)}` : "Not pulled yet", d.pages.next_check ? `Next pull ${when(d.pages.next_check)}` : "", d.pages.error ? <span className="font-medium text-red-700">{d.pages.error} can&apos;t be read</span> : "All readable"].filter(Boolean)} />
          <Step href={`${sn}/kb`} icon={<BookOpenCheck className="size-4" />} tint={SERIES.blue} title="KB Curation" big={`${d.live.toLocaleString()} live articles`}
            lines={[d.todo.total ? `${d.todo.total} waiting in To do` : "To do is clear"]} />
          {d.releases && <Step href={`${sn}/publish`} icon={<Rocket className="size-4" />} tint="#1b64be" title="Release" big={d.releases.latest ? `Version ${d.releases.latest.number}` : "No release yet"}
            lines={[d.releases.latest ? `${ago(d.releases.latest.at)} by ${d.releases.latest.by}` : "", d.releases.unreleased ? `${d.releases.unreleased} not released yet` : "Nothing waiting"].filter(Boolean)} />}
          {cb && !cb.direct && <Step href={`/${bot}/chatbot`} icon={<FileText className="size-4" />} tint="#8e4ec6" title="Chatbot KB" big={cb.version ? `Version ${cb.version.number}` : "No version yet"}
            lines={[`${cb.entries.toLocaleString()} entries`, cb.source.configured ? (cb.source.error ? <span className="font-medium text-red-700">Document check failed</span> : `Document checked ${ago(cb.source.checked_at)}`) : "Document watcher is off"]} />}
          {cb?.direct && <Step href={`/${bot}/chatbot`} icon={<Bot className="size-4" />} tint={cb.source.feed_on ? "#00a37a" : "#9aa1a9"} title="Live chatbot" last
            big={cb.source.feed_on ? "Reads the release" : "Not taking releases"} lines={[`${cb.entries.toLocaleString()} articles it may answer from`, cb.source.feed_on ? "Switch is on" : cb.source.feed_ready ? "Switch is off" : "Not connected on this server"]} />}
          {cb && !cb.direct && <Step href={d.is_admin ? `/${bot}/chatbot/publish` : undefined} icon={<Bot className="size-4" />} tint={cb.source.feed_on ? "#00a37a" : "#9aa1a9"} title="Live chatbot" last
            big={cb.source.feed_on ? "Reads KB Curation" : "Reads its Word document"} lines={[cb.source.feed_on ? "Switch is on" : cb.source.feed_ready ? "Switch is off" : "Not connected on this server"]} />}
        </Card>
      </section>

      {/* ── charts ── */}
      <div className="grid gap-6 xl:grid-cols-2">
        <section>
          <Heading title="Decisions per week" sub={`${d.decisions.total.toLocaleString()} in the last ${d.weeks} weeks.`} href={`${sn}/insights`} more="Insights" />
          <Card className="p-5">
            <div className="mb-2"><Legend parts={totals} /></div>
            <StackedColumns rows={weeks} series={[...DECISIONS]} xLabel={() => true} height={190} />
          </Card>
        </section>
        <section>
          <Heading title="Where the articles are" sub="From first draft to retired. Select a stage to open it." />
          <Card className="p-5">
            <Pipeline stages={stages} hrefFor={(k) => `${sn}/kb?state=${k}`} />
            <div className="mt-5 border-t border-line pt-4">
              <MeterList rows={[
                { label: "Live articles kept current by a web page", value: d.coverage.covered, total: d.coverage.live, empty: "No live articles yet" },
                { label: "Web pages that can be read", value: d.pages.ok, total: d.pages.total, empty: "No web pages linked yet" },
              ]} />
            </div>
          </Card>
        </section>
      </div>

      <div className="grid gap-6 xl:grid-cols-2">
        <section>
          <Heading title="Live articles by category" sub="The biggest top-level categories." href={`${sn}/kb`} more="Knowledge base" />
          <Card className="space-y-2.5 p-5">
            {d.categories.length === 0 && <p className="text-[13px] text-muted">No live articles yet.</p>}
            {d.categories.map((c) => (
              <div key={c.name} className="grid grid-cols-[minmax(0,11rem)_minmax(0,1fr)_2.5rem] items-center gap-3 text-[13px]">
                <span className="truncate" title={c.name}>{c.name}</span>
                <span className="h-2.5 overflow-hidden rounded-full bg-neutral-100"><span className="block h-full rounded-full" style={{ width: `${(c.articles / topCat) * 100}%`, background: SERIES.blue }} /></span>
                <span className="text-right font-medium tabular-nums">{c.articles}</span>
              </div>
            ))}
          </Card>
        </section>
        {d.recent.length > 0 && (
          <section>
            <Heading title="Latest activity" sub="What people and the schedule did most recently." href={`/${bot}/history`} more="History" />
            <Card className="divide-y divide-line">
              {d.recent.map((r) => (
                <div key={r.id} className="flex items-start gap-3 px-5 py-3 text-[13px]">
                  <span className={cn("mt-1.5 size-2 shrink-0 rounded-full", r.area === "chatbot" ? "bg-violet-500" : "bg-blue-500")} />
                  <p className="min-w-0 flex-1"><span className="line-clamp-2">{r.summary}</span><span className="text-xs text-muted">{r.actor} · {ago(r.at)}</span></p>
                </div>
              ))}
            </Card>
          </section>
        )}
      </div>

      <p className="flex items-center gap-1.5 text-xs text-muted"><ChartColumn className="size-3.5" /> More detail, including review speed and AI suggestions, is on <Link href={`${sn}/insights`} className="underline">Insights</Link>.</p>
    </div>
  );
}
