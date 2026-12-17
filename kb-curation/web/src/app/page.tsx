"use client";
import { ArrowRight, BookOpenCheck, Bot, CheckCircle2, ExternalLink, Globe, ListChecks, Lock, LogOut, Maximize2, Orbit, Plus, Rocket } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { api, useApi } from "@/lib/api";
import { KnowledgeMap, type MapData } from "@/components/knowledge-map";
import { NewBot } from "@/components/shell";
import { Badge, Empty, ErrorNote, Loading } from "@/components/ui";
import { ago, cn } from "@/lib/utils";

type Kb = {
  key: string; name: string; description: string; whole: boolean; live: number; total: number; todo: number; decisions: number; weeks: number;
  articles: Record<"draft" | "review" | "published" | "pending_retirement" | "retired", number>;
  pages: { total: number; ok: number; error: number; pending: number; last_checked: string | null; next_check: string | null };
  releases: { latest: { number: number; at: string; by: string; days: number } | null; unreleased: number } | null;
  last_import: string | null;
  chatbot: { direct: boolean; entries: number; waiting: number; unpublished: number; version: { number: number; at: string; entries: number } | null; feed_on: boolean } | null;
  recent: { id: number; summary: string; actor: string; at: string }[];
  chat_url: string | null;      // where people chat with its chatbot
};
type Overview = {
  user: string; is_admin: boolean; kbs: Kb[];
  totals: { kbs: number; live: number; todo: number; pages: number; page_errors: number; chatbot_waiting: number; unreleased: number; chatbots_on: number };
};

const hello = () => { const h = new Date().getHours(); return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening"; };
const initials = (name: string) => name.replace(/^TTU /, "").replace(/[^A-Za-z0-9]/g, "").slice(0, 2).toUpperCase();

/** The home page for all knowledge bases: what waits for a person in each, and where each one stands. */
export default function AllHome() {
  const router = useRouter();
  const q = useApi<Overview>("/api/home", 30000);
  const map = useApi<MapData>("/api/graph");
  const me = useApi<{ personal_kb: boolean; pk_only: boolean }>("/api/me");
  const [adding, setAdding] = useState(false);
  const pk = !!me.data?.personal_kb;
  const pkOnly = !!me.data?.pk_only;
  useEffect(() => { if (pkOnly) router.replace("/personal"); }, [pkOnly, router]);   // Personal KB is all they can use
  const d = q.data;
  const logout = async () => {
    try { await api("/api/logout", { body: {} }); } catch { /* signed out already */ }
    router.replace("/login");
  };
  return (
    <div className="min-h-full bg-subtle">
      <header className="bg-[#161616] text-white">
        <div className="flex items-center gap-2.5 px-6 py-3.5 lg:px-8">
          <div className="flex size-7 items-center justify-center rounded-lg bg-brand"><BookOpenCheck className="size-4" /></div>
          <span className="text-[15px] font-semibold tracking-tight">KB Curation</span>
          <span className="ml-2 rounded-full bg-white/10 px-2.5 py-0.5 text-xs text-neutral-300">All knowledge bases</span>
          <span className="ml-auto" />
          {pk && <Link href="/work" className="flex items-center gap-1.5 rounded-lg px-2 py-1 text-[13px] text-neutral-300 hover:bg-white/10 hover:text-white"><Orbit className="size-3.5" /> Orbit &amp; Worklog</Link>}
          {pk && <Link href="/personal" className="flex items-center gap-1.5 rounded-lg px-2 py-1 text-[13px] text-neutral-300 hover:bg-white/10 hover:text-white"><Lock className="size-3.5" /> Personal KB</Link>}
          {d && <span className="text-[13px] text-neutral-300">{d.user}</span>}
          <button onClick={logout} className="flex items-center gap-1.5 rounded-lg px-2 py-1 text-[13px] text-neutral-300 hover:bg-white/10 hover:text-white">
            <LogOut className="size-3.5" /> Sign out
          </button>
        </div>
      </header>
      <main className="mx-auto max-w-[1920px] px-6 py-7 lg:px-8">
        {q.error && !d && <ErrorNote>{q.error}</ErrorNote>}
        {!d ? (!q.error && <Loading />) : d.kbs.length === 0 ? (
          <div className="mx-auto max-w-md pt-24"><Empty title="No knowledge base yet">You don&rsquo;t have access to any knowledge base yet. Ask an admin.</Empty></div>
        ) : (
          <>
            <div className="flex flex-wrap items-end justify-between gap-4">
              <div>
            <h1 className="text-2xl font-semibold tracking-tight">{hello()}, {d.user.split(" ")[0]}</h1>
            <p className="mt-1 text-sm text-muted">
              {d.totals.todo + d.totals.chatbot_waiting === 0 ? "Nothing is waiting for a decision in any knowledge base."
                : `${(d.totals.todo + d.totals.chatbot_waiting).toLocaleString()} ${d.totals.todo + d.totals.chatbot_waiting === 1 ? "item is" : "items are"} waiting for a decision across ${d.totals.kbs} knowledge ${d.totals.kbs === 1 ? "base" : "bases"}.`}
            </p>
              </div>
              <div className="flex gap-2">
                {d.is_admin && <button onClick={() => setAdding(true)} className="flex items-center gap-1.5 rounded-[10px] border border-line bg-white px-3 py-2 text-[13px] font-medium shadow-sm hover:bg-subtle"><Plus className="size-3.5" /> New knowledge base</button>}
                {pk && <Link href="/personal" className="flex items-center gap-1.5 rounded-[10px] border border-line bg-white px-3 py-2 text-[13px] font-medium shadow-sm hover:bg-subtle"><Lock className="size-3.5" /> Personal KB</Link>}
                <Link href="/map" className="flex items-center gap-1.5 rounded-[10px] bg-ink px-3 py-2 text-[13px] font-medium text-white shadow-sm hover:bg-neutral-800"><Maximize2 className="size-3.5" /> Knowledge Map</Link>
              </div>
            </div>
            <div className="mt-6 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
              <Total icon={<BookOpenCheck className="size-4" />} label="Published articles" value={d.totals.live} sub={`in ${d.totals.kbs} knowledge ${d.totals.kbs === 1 ? "base" : "bases"}`} />
              <Total icon={<ListChecks className="size-4" />} label="Waiting for review" value={d.totals.todo} sub={d.totals.chatbot_waiting ? `plus ${d.totals.chatbot_waiting} in chatbot review` : "articles and proposed changes"} alert={d.totals.todo > 0} />
              <Total icon={<Globe className="size-4" />} label="Watched web pages" value={d.totals.pages} sub={d.totals.page_errors ? `${d.totals.page_errors} could not be read` : "all read without errors"} alert={d.totals.page_errors > 0} />
              <Total icon={<Bot className="size-4" />} label="Live chatbots on" value={d.totals.chatbots_on} sub={`of ${d.kbs.filter((k) => k.chatbot).length} chatbots`} />
            </div>
            <SectionTitle title="Knowledge bases" sub="Where each one stands, and what waits for a person." />
            <div className="grid gap-4 [grid-template-columns:repeat(auto-fit,minmax(320px,1fr))]">
              {d.kbs.map((k) => <KbCard key={k.key} k={k} admin={d.is_admin} />)}
              {d.is_admin && (
                <button onClick={() => setAdding(true)} className="group flex flex-col rounded-2xl border border-dashed border-neutral-300 bg-white/60 p-5 text-left transition-colors hover:border-neutral-400 hover:bg-white">
                  <span className="flex size-10 items-center justify-center rounded-xl bg-neutral-100 text-neutral-700"><Plus className="size-4" /></span>
                  <span className="mt-3 text-base font-semibold group-hover:underline">New knowledge base</span>
                  <span className="mt-1 text-sm text-muted">Start an empty one or from a category of another knowledge base, and give it its own chatbot that answers from it.</span>
                  <span className="mt-auto flex items-center gap-1.5 pt-4 text-[13px] font-medium">Create a knowledge base <ArrowRight className="size-3.5" /></span>
                </button>
              )}
              {pk && (
                <Link href="/work" className="group flex flex-col rounded-2xl border border-line bg-white p-5 transition-colors hover:border-neutral-300">
                  <span className="flex size-10 items-center justify-center rounded-xl bg-brand text-white"><Orbit className="size-4" /></span>
                  <span className="mt-3 text-base font-semibold group-hover:underline">Orbit &amp; Worklog</span>
                  <span className="mt-1 text-sm text-muted">Projects, sprints and tickets like Jira, and a live map of everyone&apos;s work that fills itself from Claude: where you left off, what to start with, who is on what.</span>
                  <span className="mt-auto flex items-center gap-1.5 pt-4 text-[13px] font-medium">Open Orbit <ArrowRight className="size-3.5" /></span>
                </Link>
              )}
              {pk && (
                <Link href="/personal" className="group flex flex-col rounded-2xl border border-dashed border-neutral-300 bg-white/60 p-5 transition-colors hover:border-neutral-400 hover:bg-white">
                  <span className="flex size-10 items-center justify-center rounded-xl bg-ink text-white"><Lock className="size-4" /></span>
                  <span className="mt-3 text-base font-semibold group-hover:underline">Personal KB</span>
                  <span className="mt-1 text-sm text-muted">Projects of files and notes, just for you or shared with a team. Upload PDFs, Word files and more, then ask questions and get answers only from them.</span>
                  <span className="mt-auto flex items-center gap-1.5 pt-4 text-[13px] font-medium">Open Personal KB <ArrowRight className="size-3.5" /></span>
                </Link>
              )}
            </div>
            <SectionTitle title="Knowledge Map" sub="Every knowledge base as connected pieces: categories, the web pages they follow and the chatbots. Turn on Articles to see each one."
              action={<Link href="/map" className="flex shrink-0 items-center gap-1.5 rounded-[10px] border border-line bg-white px-3 py-1.5 text-[13px] font-medium shadow-sm hover:bg-subtle"><Maximize2 className="size-3.5" /> Open full screen</Link>} />
            {map.error && !map.data ? <ErrorNote>{map.error}</ErrorNote> : !map.data ? <Loading /> : <KnowledgeMap data={map.data} height="max(620px, calc(100vh - 150px))" defaultArticles={false} wheelZoom={false} />}
          </>
        )}
      </main>
      {adding && <NewBot onClose={() => setAdding(false)} onDone={(k, chatbot) => { setAdding(false); q.reload(); router.push(chatbot ? `/${k}/chatbot/web` : `/${k}/servicenow`); }} />}
    </div>
  );
}

function SectionTitle({ title, sub, action }: { title: string; sub: string; action?: ReactNode }) {
  return (
    <div className="mb-3 mt-9 flex items-end justify-between gap-4">
      <div>
        <h2 className="text-base font-semibold tracking-tight">{title}</h2>
        <p className="mt-0.5 text-[13px] text-muted">{sub}</p>
      </div>
      {action}
    </div>
  );
}

function Total({ icon, label, value, sub, alert }: { icon: ReactNode; label: string; value: number; sub: string; alert?: boolean }) {
  return (
    <div className="flex items-center gap-4 rounded-2xl border border-line bg-white p-5 shadow-sm">
      <span className={cn("flex size-11 shrink-0 items-center justify-center rounded-xl", alert ? "bg-brand-soft text-brand" : "bg-emerald-50 text-emerald-700")}>{icon}</span>
      <div className="min-w-0">
        <p className="text-[13px] font-medium text-neutral-600">{label}</p>
        <p className="mt-0.5 flex items-baseline gap-2">
          <span className="text-3xl font-semibold tracking-tight tabular-nums">{value.toLocaleString()}</span>
          <span className="truncate text-xs text-muted">{sub}</span>
        </p>
      </div>
    </div>
  );
}

function Row({ href, icon, label, value, note, alert }: { href: string; icon: ReactNode; label: string; value: ReactNode; note?: ReactNode; alert?: boolean }) {
  return (
    <Link href={href} className="flex items-center gap-3 rounded-lg px-2 py-2 text-[13px] hover:bg-subtle">
      <span className="text-neutral-500">{icon}</span>
      <span className="min-w-0 flex-1">
        <span className="block font-medium">{label}</span>
        {note && <span className="block truncate text-xs text-muted">{note}</span>}
      </span>
      <span className={cn("shrink-0 text-base font-semibold tabular-nums", alert && "text-brand")}>{value}</span>
    </Link>
  );
}

function KbCard({ k, admin }: { k: Kb; admin: boolean }) {
  const base = `/${k.key}`;
  const cb = k.chatbot;
  const rel = k.releases;
  return (
    <section className="flex flex-col rounded-2xl border border-line bg-white p-4 shadow-sm transition-shadow hover:shadow-md">
      {/* Fixed height (two lines of name, then counts and status) so every card's rows start at the same place. */}
      <Link href={`${base}/home`} className="group flex h-[80px] items-center gap-3 rounded-xl p-1" title={k.name}>
        <span className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-ink text-sm font-semibold text-white">{initials(k.name)}</span>
        <span className="min-w-0 flex-1">
          <span className="line-clamp-2 text-base font-semibold leading-snug group-hover:underline">{k.name}</span>
          <span className="mt-1 flex items-center gap-2">
            <span className="min-w-0 flex-1 truncate text-xs text-muted">{k.live.toLocaleString()} of {k.total.toLocaleString()} published{!k.whole && " · your categories only"}</span>
            {k.todo === 0 ? <Badge tone="green" className="shrink-0 whitespace-nowrap"><CheckCircle2 className="size-3" /> Up to date</Badge> : <Badge tone="orange" className="shrink-0 whitespace-nowrap">{k.todo} to review</Badge>}
          </span>
        </span>
      </Link>
      <div className="mt-3 border-t border-line pt-2">
        <Row href={`${base}/servicenow`} icon={<ListChecks className="size-4" />} label="Waiting for review" value={k.todo.toLocaleString()} alert={k.todo > 0}
          note={k.last_import ? `ServiceNow last imported ${ago(k.last_import)}` : "Nothing imported from ServiceNow yet"} />
        <Row href={`${base}/servicenow/web-pages`} icon={<Globe className="size-4" />} label="Watched web pages" value={k.pages.total.toLocaleString()} alert={k.pages.error > 0}
          note={k.pages.total === 0 ? "No page is watched" : k.pages.error ? `${k.pages.error} could not be read` : k.pages.last_checked ? `Last checked ${ago(k.pages.last_checked)}` : "Not checked yet"} />
        {rel && <Row href={admin ? `${base}/servicenow/publish` : `${base}/home`} icon={<Rocket className="size-4" />} label="Release" value={rel.latest ? `v${rel.latest.number}` : "None"}
          note={rel.unreleased ? `${rel.unreleased} approved ${rel.unreleased === 1 ? "change" : "changes"} not released yet` : rel.latest ? `Cut ${ago(rel.latest.at)}` : "No release yet"} />}
        {cb && <Row href={`${base}/chatbot`} icon={<Bot className="size-4" />} label="Chatbot knowledge base" value={cb.entries.toLocaleString()} alert={cb.waiting > 0}
          note={<>
            <span className={cn("mr-1.5 inline-block size-1.5 rounded-full align-middle", cb.feed_on ? "bg-emerald-500" : "bg-neutral-400")} />
            {cb.feed_on ? "Live chatbot on" : "Live chatbot off"}
            {cb.direct ? " · reads the release" : cb.waiting ? ` · ${cb.waiting} to review` : cb.unpublished ? ` · ${cb.unpublished} not published` : cb.version ? ` · version ${cb.version.number}` : ""}
          </>} />}
      </div>
      {/* Pinned to the bottom, so the buttons line up across a row of cards. */}
      <div className="mt-auto pt-2">
        <p className="truncate border-t border-line px-2 pt-3 text-xs text-muted" title={k.recent[0]?.summary}>
          {k.recent[0] ? <>Latest: {k.recent[0].summary} · {ago(k.recent[0].at)}</> : "No activity yet"}
        </p>
        <div className="mt-3 flex gap-2">
          <Link href={`${base}/home`} title={`Open ${k.name}`} className="flex h-9 min-w-0 flex-1 items-center justify-center gap-1.5 whitespace-nowrap rounded-xl border border-line px-3 text-[13px] font-medium hover:bg-subtle">
            <span className="truncate">Open {k.name}</span> <ArrowRight className="size-3.5 shrink-0" />
          </Link>
          {k.chat_url && (
            <a href={k.chat_url} target="_blank" rel="noreferrer" title={k.chat_url}
              className="flex h-9 shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-xl border border-line px-3 text-[13px] font-medium hover:bg-subtle">
              <Bot className="size-3.5" /> Chatbot <ExternalLink className="size-3 text-neutral-500" />
            </a>
          )}
        </div>
      </div>
    </section>
  );
}
