"use client";
import { AlertTriangle, ArrowRight, CheckCircle2, Clock, FileClock, Globe, ListChecks, Rocket, Sparkles, Unlink } from "lucide-react";
import Link from "next/link";
import { useState, type ReactNode } from "react";
import { useApi } from "@/lib/api";
import { useUrlState } from "@/lib/url-state";
import { HEALTH_LABEL, KIND_LABEL, type SnHealthReport, type SnInsights, type SnKind } from "@/lib/sn";
import { useBot } from "@/components/shell";
import { ErrorNote, Loading, Page } from "@/components/ui";
import { AgeBar, Leaderboard, Legend, MeterList, Pipeline, SERIES, SERIES_DARK, StackedColumns, type Part } from "@/components/charts";
import { cn } from "@/lib/utils";

const RANGES = [["4", "4 weeks"], ["12", "12 weeks"], ["26", "26 weeks"]] as const;
type Range = (typeof RANGES)[number][0];
const DECISIONS = [
  { key: "sent_back", label: "Sent back", color: SERIES_DARK.aqua },
  { key: "published", label: "Published", color: SERIES_DARK.blue },
  { key: "retired", label: "Retired", color: SERIES_DARK.magenta },
] as const;
const day = (s: string) => new Date(s).toLocaleDateString(undefined, { month: "short", day: "numeric", timeZone: "UTC" });
const n = (x: number, one: string, many = `${one}s`) => `${x.toLocaleString()} ${x === 1 ? one : many}`;
const ago = (days: number) => (days === 0 ? "today" : days === 1 ? "yesterday" : `${days} days ago`);
const span = (h: number) => (h < 1 ? "under an hour" : h < 48 ? `${Math.round(h)} hours` : `${Math.round(h / 24)} days`);
const tail = (path: string) => path.split(" > ").slice(-2).join(" › ");

export default function SnInsightsPage() {
  const bot = useBot();
  const [range, setRange] = useUrlState<Range>("weeks", "12");
  const q = useApi<SnInsights>(`/api/chatbots/${bot}/servicenow/insights?weeks=${range}`);
  return (
    <Page wide>
      {q.error && <ErrorNote>{q.error}</ErrorNote>}
      {!q.data ? (!q.error && <Loading />) : <Body d={q.data} bot={bot} range={range} setRange={setRange} />}
    </Page>
  );
}

type Issue = { tone: "high" | "medium" | "low"; icon: ReactNode; title: string; detail: string; href: string; action: string };

/** What a person should look at, most pressing first. */
function issues(d: SnInsights, bot: string): Issue[] {
  const out: Issue[] = [];
  const base = `/${bot}/servicenow`;
  if (d.pages.error) out.push({ tone: "high", icon: <Globe className="size-4" />, title: `${n(d.pages.error, "web page")} can't be read`,
    detail: d.pages.broken.filter((p) => p.status === "error").slice(0, 2).map((p) => p.title).join(" · ") || "The articles they keep current are not being checked.", href: `${base}/web-pages`, action: "Fix" });
  if (d.todo.total > d.decisions.total && d.todo.total >= 10) out.push({ tone: d.todo.total >= 5 * Math.max(d.decisions.total, 1) ? "high" : "medium", icon: <ListChecks className="size-4" />,
    title: `Review is not keeping up: ${d.todo.total.toLocaleString()} waiting, ${n(d.decisions.total, "decision")} in ${d.weeks} weeks`,
    detail: Object.entries(d.todo.kinds).sort((a, b) => (b[1] ?? 0) - (a[1] ?? 0)).slice(0, 3).map(([k, v]) => `${KIND_LABEL[k as SnKind]?.label ?? k}: ${v}`).join(" · "), href: base, action: "Open To do" });
  const oldest = d.todo.oldest[0];
  if (oldest && oldest.days >= 14) out.push({ tone: oldest.days >= 30 ? "high" : "medium", icon: <Clock className="size-4" />, title: `The oldest item in To do has waited ${n(oldest.days, "day")}`,
    detail: `“${oldest.title}”`, href: `${base}/article/${oldest.id}`, action: "Open" });
  if (d.releases?.unreleased) out.push({ tone: "medium", icon: <Rocket className="size-4" />, title: `${n(d.releases.unreleased, "published change")} not released yet`,
    detail: "The chatbot reads releases, so it does not have these yet.", href: `${base}/publish`, action: "Release" });
  if (d.ai.waiting) out.push({ tone: "medium", icon: <Sparkles className="size-4" />, title: `${n(d.ai.waiting, "AI suggestion")} waiting for a decision`,
    detail: "Suggested from web pages that changed.", href: base, action: "Review" });
  d.coverage.gaps.slice(0, 2).forEach((g) => out.push({ tone: "low", icon: <Unlink className="size-4" />, title: `${n(g.articles, "live article")} in “${tail(g.category)}” ${g.articles === 1 ? "has" : "have"} no web page`,
    detail: "Nothing tells you when the source for these changes.", href: `${base}/web-pages`, action: "Link a page" }));
  if (d.stale.count) out.push({ tone: "low", icon: <FileClock className="size-4" />, title: `${n(d.stale.count, "live article")} not updated in over a year`,
    detail: d.stale.oldest.slice(0, 2).map((a) => a.title).join(" · "), href: `${base}/kb`, action: "Browse" });
  return out;
}

/** Which live articles to look at first, from everything the platform knows about each one. */
function HealthSection({ bot }: { bot: string }) {
  const [mine, setMine] = useState(false);
  const h = useApi<SnHealthReport>(`/api/chatbots/${bot}/servicenow/health${mine ? "?mine=true" : ""}`);
  const d = h.data;
  if (!d || d.total === 0) return null;
  const tone = { good: "bg-emerald-500", watch: "bg-amber-400", attention: "bg-orange-500" } as const;
  return (
    <section>
      <Heading title="Article health" sub="One score per live article, from Signal, the support site, Try in chatbot, its age and its dates." />
      <Panel className="p-5">
        <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-[13px]">
          {(["attention", "watch", "good"] as const).map((k) => (
            <span key={k} className="flex items-center gap-2"><span className={cn("size-2.5 rounded-full", tone[k])} />
              <span className="font-semibold tabular-nums">{d.counts[k].toLocaleString()}</span> <span className="text-muted">{HEALTH_LABEL[k].toLowerCase()}</span></span>
          ))}
          <span className="text-muted">{n(d.no_owner, "article has", "articles have")} no owner</span>
          {d.overdue > 0 && <span className="text-orange-700">{n(d.overdue, "review")} overdue</span>}
          {d.due_soon > 0 && <span className="text-muted">{n(d.due_soon, "review")} due in 30 days</span>}
          <label className="ml-auto flex items-center gap-2 text-muted"><input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} /> Only mine</label>
        </div>
        {d.articles.length === 0 ? (
          <p className="mt-4 flex items-center gap-2 text-[13px] text-neutral-600"><CheckCircle2 className="size-4 text-emerald-600" /> {mine ? "Nothing of yours needs a look." : "Nothing is known to be wrong with any live article."}</p>
        ) : (
          <div className="mt-4 divide-y divide-line border-t border-line">
            {d.articles.slice(0, 12).map((a) => (
              <Link key={a.id} href={`/${bot}/servicenow/article/${a.id}`} className="group flex items-start gap-4 py-3 hover:bg-subtle">
                <span className={cn("mt-0.5 w-10 shrink-0 rounded-lg px-1.5 py-1 text-center text-xs font-semibold tabular-nums text-white", tone[a.level])}>{a.score}</span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium text-ink">{a.number ? `${a.number} · ` : ""}{a.title}</span>
                  <span className="mt-0.5 block text-xs text-muted">{a.reasons.join(" · ")}</span>
                </span>
                <span className="shrink-0 text-xs text-muted">{a.owner ?? "No owner"}</span>
              </Link>
            ))}
          </div>
        )}
        {d.articles.length > 12 && <p className="mt-3 text-xs text-muted">And {(d.articles.length - 12 + d.more).toLocaleString()} more with something to look at.</p>}
      </Panel>
    </section>
  );
}

function Body({ d, bot, range, setRange }: { d: SnInsights; bot: string; range: Range; setRange: (r: Range) => void }) {
  const [table, setTable] = useState(false);
  const list = issues(d, bot);
  const pressing = list.filter((i) => i.tone === "high").length;
  const minor = list.filter((i) => i.tone === "medium").length;
  const oldest = d.todo.oldest[0];
  const decided = d.ai.accepted + d.ai.rejected;
  const weeks = d.decisions.by_week.map((w) => ({ key: w.week, label: day(w.week), values: { published: w.published, sent_back: w.sent_back, retired: w.retired } as Record<string, number> }));
  const every = Math.ceil(weeks.length / 6);
  const totals: Part[] = DECISIONS.map((s) => ({ ...s, value: weeks.reduce((x, w) => x + (w.values[s.key] ?? 0), 0) }));
  const stages: Part[] = [
    { key: "draft", label: "Draft", value: d.articles.draft, color: SERIES.aqua },
    { key: "review", label: "In review", value: d.articles.review, color: SERIES.orange },
    { key: "published", label: "Published", value: d.articles.published, color: SERIES.blue },
    { key: "pending_retirement", label: "Pending retirement", value: d.articles.pending_retirement, color: SERIES.yellow },
    { key: "retired", label: "Retired", value: d.articles.retired, color: SERIES.magenta },
  ];
  const kinds = Object.entries(d.todo.kinds).sort((a, b) => (b[1] ?? 0) - (a[1] ?? 0));
  const rel = d.releases;
  const headline = d.todo.total === 0 ? "Review is caught up."
    : d.decisions.total === 0 ? `${n(d.todo.total, "change")} waiting, and none decided in ${d.weeks} weeks.`
    : `${n(d.todo.total, "change is", "changes are")} waiting for a reviewer.`;
  const kpis: [string, string, string][] = [
    ["Live articles", d.live.toLocaleString(), `${d.internal.toLocaleString()} internal only`],
    ["Waiting in To do", d.todo.total.toLocaleString(), oldest ? `oldest ${n(oldest.days, "day")}` : "nothing waiting"],
    [`Decisions in ${d.weeks} weeks`, d.decisions.total.toLocaleString(), d.decisions.people.length ? `by ${n(d.decisions.people.length, "person", "people")}` : "none yet"],
    ["AI suggestions accepted", d.ai.accept_rate === null ? "—" : `${Math.round(d.ai.accept_rate * 100)}%`, d.ai.suggested ? `${decided} of ${d.ai.suggested} decided` : "none in this period"],
    ["Web pages readable", `${d.pages.ok}/${d.pages.total}`, d.pages.error ? `${d.pages.error} can't be read` : "all readable"],
  ];

  return (
    <div className="space-y-6">
      {/* ── summary band ── */}
      <section className="overflow-hidden rounded-3xl bg-[#161616] text-white">
        <div className="grid gap-8 p-7 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)] lg:p-9">
          <div className="flex min-w-0 flex-col">
            <div className="flex flex-wrap items-center gap-3">
              <span className="text-[11px] font-medium uppercase tracking-[0.14em] text-neutral-400">Insights</span>
              <span className={cn("inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium", pressing ? "bg-orange-400/15 text-orange-300" : minor ? "bg-amber-300/15 text-amber-200" : "bg-emerald-400/15 text-emerald-300")}>
                {pressing || minor ? <AlertTriangle className="size-3.5" /> : <CheckCircle2 className="size-3.5" />}
                {pressing ? `${n(pressing, "thing needs", "things need")} attention` : minor ? `${n(minor, "thing")} to look at` : "On track"}
              </span>
            </div>
            <h1 className="mt-5 text-[32px] font-semibold leading-[1.15] tracking-tight">{headline}</h1>
            <p className="mt-3 max-w-xl text-[15px] leading-relaxed text-neutral-400">
              {d.live.toLocaleString()} articles are live. A web page keeps {d.coverage.live ? Math.round((d.coverage.covered / d.coverage.live) * 100) : 0}% of them current.
              {rel?.latest ? ` Version ${rel.latest.number} was released ${ago(rel.latest.days)}.` : rel ? " Nothing has been released yet." : ""}
            </p>
            <div className="mt-auto flex flex-wrap gap-2 pt-7">
              <Link href={`/${bot}/servicenow`} className="inline-flex h-9 items-center gap-1.5 rounded-[10px] bg-white px-3.5 text-[13px] font-medium text-ink hover:bg-neutral-200">Open To do <ArrowRight className="size-3.5" /></Link>
              <div className="inline-flex rounded-[10px] bg-white/10 p-0.5" role="group" aria-label="Period">
                {RANGES.map(([v, l]) => (
                  <button key={v} onClick={() => setRange(v)} aria-pressed={range === v}
                    className={cn("h-8 rounded-lg px-3 text-[13px] font-medium transition-colors", range === v ? "bg-white text-ink" : "text-neutral-300 hover:text-white")}>{l}</button>
                ))}
              </div>
            </div>
          </div>
          <div className="min-w-0 rounded-2xl bg-white/[0.04] p-5 ring-1 ring-white/10">
            <div className="mb-3 flex items-start justify-between gap-3">
              <div>
                <h2 className="text-sm font-semibold">Review decisions per week</h2>
                <p className="mt-0.5 text-xs text-neutral-400">Since {day(d.since)}. Keeping an article published counts as published.</p>
              </div>
              <button onClick={() => setTable((t) => !t)} className="shrink-0 text-xs font-medium text-neutral-200 underline underline-offset-2 hover:text-white">{table ? "Show chart" : "Show table"}</button>
            </div>
            {table ? (
              <div className="scroll-thin max-h-[230px] overflow-y-auto">
                <table className="w-full text-xs">
                  <thead><tr className="text-left text-neutral-400"><th className="py-1 font-medium">Week of</th>{DECISIONS.map((s) => <th key={s.key} className="py-1 text-right font-medium">{s.label}</th>)}</tr></thead>
                  <tbody>{weeks.map((w) => (
                    <tr key={w.key} style={{ borderTop: "1px solid rgba(255,255,255,.1)" }}><td className="py-1">{w.label}</td>
                      {DECISIONS.map((s) => <td key={s.key} className="py-1 text-right tabular-nums">{w.values[s.key]}</td>)}</tr>
                  ))}</tbody>
                </table>
              </div>
            ) : (
              <>
                <div className="mb-2"><Legend parts={totals} dark /></div>
                <StackedColumns rows={weeks} series={[...DECISIONS]} xLabel={(i) => (weeks.length - 1 - i) % every === 0} dark height={200} />
              </>
            )}
          </div>
        </div>
        <dl className="grid grid-cols-2 gap-px bg-white/10 pt-px xl:grid-cols-5">
          {kpis.map(([label, value, sub]) => (
            <div key={label} className="bg-[#161616] px-7 py-5 last:col-span-2 xl:last:col-span-1 lg:px-9">
              <dt className="text-xs text-neutral-400">{label}</dt>
              <dd className="mt-1 text-[26px] font-semibold leading-tight">{value}</dd>
              <dd className="mt-0.5 text-xs text-neutral-500">{sub}</dd>
            </div>
          ))}
        </dl>
      </section>

      {/* ── pipeline ── */}
      <section>
        <Heading title="Where the articles are" sub={`${n(d.total, "article")}, from first draft to retired. Select a stage to open it.`} />
        <Pipeline stages={stages} hrefFor={(k) => `/${bot}/servicenow/kb?state=${k}`} />
      </section>

      <HealthSection bot={bot} />

      {/* ── attention + automation ── */}
      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
        <section>
          <Heading title="What needs attention" sub="Most pressing first." />
          {list.length === 0 ? (
            <Panel className="flex items-center gap-3 p-5 text-[13px] text-neutral-600"><CheckCircle2 className="size-5 text-emerald-600" /> Nothing needs attention right now.</Panel>
          ) : (
            <Panel className="divide-y divide-line">
              {list.map((i, k) => (
                <Link key={k} href={i.href} className="group flex items-center gap-4 px-5 py-4 hover:bg-subtle">
                  <span className={cn("flex size-9 shrink-0 items-center justify-center rounded-xl", i.tone === "high" ? "bg-orange-100 text-orange-700" : i.tone === "medium" ? "bg-amber-50 text-amber-700" : "bg-neutral-100 text-neutral-500")}>{i.icon}</span>
                  <span className="min-w-0 flex-1">
                    <span className="block text-sm font-medium text-ink">{i.title}</span>
                    <span className="mt-0.5 block truncate text-xs text-muted">{i.detail}</span>
                  </span>
                  <span className="flex shrink-0 items-center gap-1 text-xs font-medium text-ink opacity-70 group-hover:opacity-100">{i.action} <ArrowRight className="size-3.5" /></span>
                </Link>
              ))}
            </Panel>
          )}
        </section>

        <section>
          <Heading title="Is the automation working?" sub={`Web pages and AI suggestions, last ${d.weeks} weeks.`} />
          <Panel className="p-5">
            <MeterList rows={[
              { label: "Live articles kept current by a web page", value: d.coverage.covered, total: d.coverage.live, empty: "No live articles yet" },
              { label: "Web pages that can be read", value: d.pages.ok, total: d.pages.total, empty: "No web pages linked yet",
                note: d.pages.last_checked ? `Last check ${new Date(d.pages.last_checked).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}` : undefined },
              { label: "AI suggestions that got a decision", value: decided, total: d.ai.suggested, empty: "No suggestions in this period" },
              { label: "Decided suggestions that were accepted", value: d.ai.accepted, total: decided, empty: "None decided yet",
                note: d.ai.median_hours === null ? undefined : `A decision typically takes ${span(d.ai.median_hours)}` },
            ]} />
            <dl className="mt-5 grid grid-cols-3 gap-2 border-t border-line pt-4 text-center">
              {([["Pages that changed", d.pages.checks.changed], ["Full reviews", d.pages.checks.reviewed], ["Failed checks", d.pages.checks.error]] as const).map(([l, v]) => (
                <div key={l}><dd className="text-lg font-semibold tabular-nums">{v}</dd><dt className="text-[11px] text-muted">{l}</dt></div>
              ))}
            </dl>
            <p className="mt-3 text-[11px] text-muted">Checks that found no change aren&apos;t counted.</p>
          </Panel>
        </section>
      </div>

      {/* ── backlog, people, releases ── */}
      <div className="grid items-start gap-6 lg:grid-cols-3">
        <section>
          <Heading title="How long To do has waited" sub={n(d.todo.total, "item")} />
          <Panel className="p-5">
            <AgeBar buckets={d.todo.ages} label="To do by age" />
            {kinds.length > 0 && (
              <div className="mt-4 flex flex-wrap gap-1.5 border-t border-line pt-4">
                {kinds.map(([k, v]) => <span key={k} className="rounded-full bg-neutral-100 px-2.5 py-1 text-xs text-neutral-700">{KIND_LABEL[k as SnKind]?.label ?? k} <b className="ml-0.5 font-semibold text-ink">{v}</b></span>)}
              </div>
            )}
          </Panel>
        </section>

        <section>
          <Heading title="Who is reviewing" sub={`Decisions per person, last ${d.weeks} weeks.`} />
          <Panel className="p-5">
            {d.decisions.people.length ? <Leaderboard rows={d.decisions.people} unit="decisions" /> : <p className="py-6 text-center text-[13px] text-muted">No decisions in this period.</p>}
          </Panel>
        </section>

        <section>
          {rel ? (
            <>
              <Heading title="Releases" sub={rel.unreleased ? `${n(rel.unreleased, "published change")} not released yet.` : "Everything published is released."} />
              <Panel className="p-5">
                {rel.recent.length === 0 ? <p className="py-6 text-center text-[13px] text-muted">No release yet.</p> : (
                  <ol className="relative space-y-4 before:absolute before:bottom-2 before:left-[13px] before:top-2 before:w-px before:bg-line">
                    {rel.recent.map((v, i) => (
                      <li key={v.number} className="relative flex gap-3">
                        <span className={cn("z-10 flex size-7 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold", i === 0 ? "bg-ink text-white" : "border border-line bg-white text-neutral-600")}>v{v.number}</span>
                        <span className="min-w-0">
                          <span className="block truncate text-[13px] font-medium" title={v.note}>{v.note || `Version ${v.number}`}</span>
                          <span className="block text-xs text-muted">{day(v.at)} · {v.by} · {v.stats.total ?? 0} articles</span>
                        </span>
                      </li>
                    ))}
                  </ol>
                )}
                <Link href={`/${bot}/servicenow/publish`} className="mt-4 inline-flex items-center gap-1 text-xs font-medium text-ink hover:underline">Open Release <ArrowRight className="size-3.5" /></Link>
              </Panel>
            </>
          ) : (
            <>
              <Heading title="Waiting the longest" sub="The oldest items in To do." />
              <Panel className="divide-y divide-line">
                {d.todo.oldest.length === 0 && <p className="px-5 py-6 text-center text-[13px] text-muted">Nothing is waiting.</p>}
                {d.todo.oldest.map((a) => (
                  <Link key={a.id} href={`/${bot}/servicenow/article/${a.id}`} className="flex items-center gap-3 px-5 py-3 text-[13px] hover:bg-subtle">
                    <span className="min-w-0 flex-1 truncate">{a.title}</span><span className="shrink-0 text-xs text-muted">{n(a.days, "day")}</span>
                  </Link>
                ))}
              </Panel>
            </>
          )}
        </section>
      </div>
      <p className="text-xs text-muted">Updated {new Date(d.generated_at).toLocaleString()}. Weeks start on Monday (UTC).</p>
    </div>
  );
}

const Heading = ({ title, sub }: { title: string; sub?: string }) => (
  <div className="mb-3"><h2 className="text-[15px] font-semibold tracking-tight text-ink">{title}</h2>{sub && <p className="text-xs text-muted">{sub}</p>}</div>
);
const Panel = ({ children, className }: { children: ReactNode; className?: string }) => <div className={cn("overflow-hidden rounded-2xl border border-line bg-white", className)}>{children}</div>;
