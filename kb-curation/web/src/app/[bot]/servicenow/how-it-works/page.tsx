"use client";
import Link from "next/link";
import { Fragment, useRef, useState, type ReactNode } from "react";
import { Play, X } from "lucide-react";
import { useApi } from "@/lib/api";
import type { SnState } from "@/lib/sn";
import { useBot } from "@/components/shell";
import { Badge, Card, ErrorNote, Loading, Page, PageHeader, SnStateBadge, Tabs } from "@/components/ui";
import { cn } from "@/lib/utils";

type Step = { t: string; you?: boolean; who: string; d: ReactNode; see?: [string, string]; stat?: [ReactNode, string]; after?: ReactNode };
// The parts of the Home numbers this page shows beside each step.
type Flow = {
  total: number; live: number; last_import: string | null;
  todo: { total: number };
  pages: { total: number; error: number };
  releases: { latest: { number: number; at: string } | null; unreleased: number } | null;
  chatbot: { direct?: boolean; entries: number; waiting: number; unpublished: number; version: { number: number; at: string } | null; source: { configured: boolean; feed_on: boolean; feed_ready: boolean } } | null;
};
const day = (s: string) => new Date(s).toLocaleDateString(undefined, { month: "short", day: "numeric" });

const LIFE: { s: SnState; d: string; moves: string[]; by: string }[] = [
  { s: "draft", d: "Being written or edited. Not in To do, not in releases.", moves: ["Send for review →"], by: "Anyone who writes" },
  { s: "review", d: "Waiting for a reviewer in To do. AI suggestions start here.", moves: ["Publish →", "← Send back to draft"], by: "A reviewer" },
  { s: "published", d: "The approved article. Edit starts a new draft version; this one stays published meanwhile. Reaches the chatbot at the next release.", moves: ["Suggest retiring →"], by: "Anyone, or the AI" },
  { s: "pending_retirement", d: "Someone, or the AI, thinks it's out of date. Still published until a reviewer decides.", moves: ["Retire →", "← Keep published"], by: "A reviewer" },
  { s: "retired", d: "Out of use. Kept, and still in releases, labeled Retired.", moves: ["Restore (back to draft)"], by: "A reviewer" },
];

// A narrated tour (with captions), rebuilt from kb-curation/tour-video. Files live in web/public/how-it-works.
const TOUR = `${process.env.NEXT_PUBLIC_BASE_PATH ?? ""}/how-it-works`;

function VideoTour() {
  const [open, setOpen] = useState(false);
  const video = useRef<HTMLVideoElement>(null);
  if (!open) {
    return (
      <button type="button" onClick={() => setOpen(true)}
        className="group mb-5 flex w-full items-center gap-4 rounded-2xl border border-line bg-white p-2.5 pr-5 text-left transition hover:border-neutral-300 hover:shadow-sm">
        <span className="relative block aspect-video w-44 shrink-0 overflow-hidden rounded-xl bg-neutral-100">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={`${TOUR}/tour-poster.jpg`} alt="" className="size-full object-cover" />
          <span className="absolute inset-0 flex items-center justify-center bg-black/10 transition group-hover:bg-black/20">
            <span className="flex size-10 items-center justify-center rounded-full bg-white/95 shadow"><Play className="ml-0.5 size-4 fill-ink text-ink" /></span>
          </span>
        </span>
        <span className="min-w-0">
          <span className="block text-sm font-semibold text-ink">Watch the 2½-minute tour</span>
          <span className="mt-0.5 block text-[13px] text-muted">From ServiceNow to the live chatbot: Home, web pages, AI suggestions, review, release and the chatbot KB. Narrated, with captions.</span>
        </span>
        <span className="ml-auto hidden shrink-0 text-xs font-medium text-ink sm:block">Play ▸</span>
      </button>
    );
  }
  return (
    <div className="mb-5 overflow-hidden rounded-2xl border border-line bg-black">
      <video ref={video} controls autoPlay playsInline preload="auto" poster={`${TOUR}/tour-poster.jpg`} className="aspect-video w-full"
        onLoadedMetadata={() => { const t = video.current?.textTracks[0]; if (t) t.mode = "showing"; }}>
        <source src={`${TOUR}/tour.mp4`} type="video/mp4" />
        <track kind="captions" src={`${TOUR}/tour.vtt`} srcLang="en" label="English" default />
      </video>
      <div className="flex items-center justify-between bg-white px-4 py-2 text-xs text-muted">
        <span>How KB Curation works · 2½ min · captions on (turn them off in the player)</span>
        <button type="button" onClick={() => setOpen(false)} className="flex items-center gap-1 rounded-md px-2 py-1 font-medium text-ink hover:bg-neutral-100">
          <X className="size-3.5" /> Close
        </button>
      </div>
    </div>
  );
}

export default function SnHowItWorksPage() {
  const bot = useBot();
  const [tab, setTab] = useState<"big" | "life" | "chatbot">("big");
  const o = useApi<Flow>(`/api/chatbots/${bot}/home`);
  const d = o.data;
  const cb = d?.chatbot;
  const rel = d?.releases?.latest;

  const all: Step[] = d ? [
    { t: "ServiceNow articles", who: "Import, can run again", see: ["See them in Knowledge base", "/servicenow/kb"],
      d: "The help articles come from ServiceNow with their categories, state (draft, in review, published…), keywords and flags (Internal only when there's no \"Public view\"). On a new import: changed only in ServiceNow, ServiceNow wins; changed only here, this app wins; changed in both, ServiceNow's version waits for a reviewer.",
      stat: d.last_import ? [d.total, `articles, pulled ${day(d.last_import)}`] : ["—", "not imported yet"] },
    { t: "Link web pages", you: true, who: "You", see: ["See them in Web pages", "/servicenow/web-pages"],
      d: "Each category is linked to the TTU web pages its articles are based on.", stat: [d.pages.total, "pages watched"] },
    { t: "Scheduled check", who: "Automatic", d: "A TTU page is read again every hour, on the hour; a page on another site, such as a Canvas guide, once a day at 3 a.m. You can also press Check now. Each read is compared with the last one. Web pages shows when each was last pulled.",
      after: <p className="ml-11 rounded-lg border border-orange-200 bg-orange-50 px-3 py-1.5 text-xs text-orange-700">If a page can&apos;t be read, it shows in To do → Needs attention{d.pages.error ? ` (${d.pages.error} now)` : ""}</p> },
    { t: "AI suggests a change", who: "Automatic",
      d: <>When a page changed, the AI reads what changed and suggests one of:
        <span className="mt-2 flex flex-wrap gap-1.5"><Badge tone="amber">A change, in review</Badge><Badge tone="amber">A new article, in review</Badge><Badge tone="orange">Pending retirement</Badge></span></>,
      after: <p className="ml-11 rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-1.5 text-xs text-indigo-700">Or a person writes or edits one in Knowledge base and sends it for review. It joins here.</p> },
    { t: "Review", you: true, who: "You", see: ["Happens in To do", "/servicenow"], stat: [d.todo.total, "waiting now"],
      d: "Open the suggestion to see why it was made, which web page it came from and exactly what changed. Publish it or send it back to draft. For a retirement: retire it or keep it published. The published article stays live the whole time." },
    { t: "Release", you: true, who: "Admins", see: ["Happens in Release", "/servicenow/publish"],
      stat: rel ? [`v${rel.number}`, `since ${day(rel.at)}`] : ["—", "none yet"],
      d: <>Saves a numbered version of the whole knowledge base, every article labeled with its state and flags. It is the record of exactly what was approved, and when. Until an article is in a release it shows as &quot;Published, not released yet&quot;{d.releases?.unreleased ? <> ({d.releases.unreleased} now)</> : null}.</> },
    { t: "Chatbot review", you: true, who: "You", see: ["Happens in Chatbot → Review", "/chatbot/review"], stat: cb ? [cb.waiting, "waiting now"] : undefined,
      d: "The chatbot has its own, shorter knowledge base, written for students and parents. Each entry follows a KB Curation article. When that article is published, changed or retired, the matching change waits here: approve it, edit it first, or turn it down.",
      after: <p className="ml-11 rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-1.5 text-xs text-indigo-700">Or edit an entry yourself in Chatbot KB → View on one page. That needs no review and goes out with the next version.</p> },
    { t: "Publish the chatbot KB", you: true, who: "Admins", see: ["Happens in Chatbot → Publish", "/chatbot/publish"],
      stat: cb?.version ? [`v${cb.version.number}`, `${cb.entries} entries`] : ["—", "none yet"],
      d: <>Saves the approved chatbot knowledge base as a numbered version. Nothing approved reaches the chatbot before this{cb?.unpublished ? <> ({cb.unpublished} approved and not published yet)</> : null}.</> },
    { t: "Live chatbot answers", who: "Automatic", stat: cb ? [cb.source.feed_on ? "On" : "Off", "the switch"] : undefined,
      d: <>With the switch <b>Chatbot uses KB Curation</b> on (Chatbot → Publish), the live chatbot reads the latest published version at its next check (every minute), within a few minutes. With it off, the chatbot answers from its own Word document.</> },
  ] : [];
  // a chatbot that reads the release itself: no chatbot KB steps, and the release is what it answers from
  const steps: Step[] = all.filter((s) => !cb?.direct || (s.t !== "Chatbot review" && s.t !== "Publish the chatbot KB"))
    .map((s): Step => !cb?.direct ? s
      : s.t === "Release" ? { ...s, d: <>Saves a numbered version of the whole knowledge base, every article labeled with its state and flags. <b>This is what the chatbot answers from</b>: this chatbot has no separate chatbot KB, so a published article reaches it with the next release.</> }
      : s.t === "Live chatbot answers" ? { ...s, d: <>With the switch <b>Chatbot uses this knowledge base</b> on (Release), the live chatbot reads the latest release at its next check (every minute), within a few minutes: every published article that isn&apos;t Internal only ({cb.entries.toLocaleString()} now). With it off, the chatbot keeps what it has.</> }
      : s);
  const tabs: { value: "big" | "life" | "chatbot"; label: string }[] = [{ value: "big", label: "The big picture" }, { value: "life", label: "An article's life" }, ...(cb?.direct ? [] : [{ value: "chatbot" as const, label: "The chatbot KB" }])];

  return (
    <Page>
      <PageHeader title="How it works" description={tab === "big" ? "How an answer gets from ServiceNow to the live chatbot, and where a person steps in."
        : tab === "life" ? "The same states as ServiceNow. Every article is in exactly one." : "The chatbot's own knowledge base, and how it stays in step with KB Curation."} />
      <VideoTour />
      <Tabs className="mb-5" value={tab} onChange={setTab} items={tabs} />
      {o.error && <ErrorNote>{o.error}</ErrorNote>}
      {tab === "big" ? (!d ? (!o.error && <Loading />) : (
        <div className="grid gap-6 lg:grid-cols-[1fr_260px]">
          <div>
            {steps.map((s, i) => (
              <Fragment key={s.t}>
                {i > 0 && <p className="ml-11 py-1 text-neutral-300">↓</p>}
                <Card className={cn("flex gap-3 p-4", s.you ? "border-ink" : "text-neutral-500")}>
                  <span className={cn("flex size-8 shrink-0 items-center justify-center rounded-full text-sm font-semibold", s.you ? "bg-ink text-white" : "bg-neutral-100 text-neutral-500")}>{i + 1}</span>
                  <div className="min-w-0 flex-1 text-[13px]">
                    <p className={cn("font-semibold", s.you && "text-ink")}>{s.t} <span className="ml-1 text-xs font-normal text-muted">{s.who}</span></p>
                    <div className="mt-0.5">{s.d}</div>
                    {s.see && <Link href={`/${bot}${s.see[1]}`} className="mt-1.5 inline-block text-xs font-medium text-ink underline">{s.see[0]} →</Link>}
                  </div>
                  {s.stat && <div className="shrink-0 text-right"><p className="text-xl font-semibold tabular-nums text-ink">{s.stat[0]}</p><p className="text-xs text-muted">{s.stat[1]}</p></div>}
                </Card>
                {s.after && <div className="mt-2">{s.after}</div>}
              </Fragment>
            ))}
          </div>
          <div className="space-y-4 text-[13px]">
            <Card className="p-4">
              <p className="mb-1 font-semibold">Start on Home</p>
              Home shows what needs you right now and the same flow with live numbers. <Link href={`/${bot}/home`} className="font-medium underline">Open Home →</Link>
            </Card>
            <Card className="p-4">
              <p className="mb-2 font-semibold">Who does what</p>
              <p className="flex items-center gap-2"><span className="size-4 rounded-full bg-ink" /> A person does this step</p>
              <p className="mt-1 flex items-center gap-2"><span className="size-4 rounded-full bg-neutral-200" /> Happens on its own</p>
            </Card>
            <Card className="p-4">
              <p className="mb-1 font-semibold">Everything is recorded</p>
              Every step above, including who decided and why, is kept in <Link href={`/${bot}/history`} className="font-medium underline">History →</Link>
            </Card>
            <Card className="p-4">
              <p className="mb-1 font-semibold">Safe by design</p>
              {cb?.direct ? <>The AI only suggests. Nothing reaches students until a person publishes the article <b>and</b> an admin releases a version.</>
                : <>The AI only suggests. Nothing reaches students until a person publishes the article, approves it for the chatbot <b>and</b> publishes a chatbot KB version.</>}
            </Card>
          </div>
        </div>
      )) : tab === "life" ? (
        <>
          <div className="grid gap-3 md:grid-cols-5">
            {LIFE.map((x) => (
              <Card key={x.s} className={cn("flex flex-col gap-2 p-3.5 text-[13px]", (x.s === "published" || x.s === "pending_retirement") && "border-green-300")}>
                <span><SnStateBadge status={x.s} /></span>
                <p className="flex-1">{x.d}</p>
                <div className="flex flex-col gap-1">{x.moves.map((m) => <span key={m} className="rounded-md bg-neutral-100 px-2 py-1 text-xs font-medium">{m}</span>)}</div>
                <p className="text-xs text-muted">{x.by}</p>
              </Card>
            ))}
            <p className="rounded-lg bg-green-50 px-3 py-2 text-center text-[13px] text-green-800 md:col-span-3 md:col-start-3">⬆ In every <b>Release</b>, labeled with state and flags. Draft and In review stay out.</p>
          </div>
          <div className="mt-5 grid gap-4 md:grid-cols-2">
            <Card className="p-4 text-[13px] leading-relaxed">
              <p className="mb-1.5 text-sm font-semibold">Flags and keywords</p>
              <p><Badge tone="violet">Internal only</Badge> For staff, not students or parents. Set on import when ServiceNow has no &quot;Public view&quot; (for example K12 Agents only). A reviewer can change it.</p>
              <p className="mt-1.5">Anyone can add a new flag from an article&apos;s Flags checklist, and it&apos;s then there for every article. Flags go into every release after the state.</p>
              <p className="mt-1.5">Keywords come from ServiceNow with each import. They show on the article and are included in search.</p>
            </Card>
            <Card className="p-4 text-[13px] leading-relaxed">
              <p className="mb-1.5 text-sm font-semibold">One article, many versions</p>
              <p>ServiceNow keeps each version as its own record. Here, one article keeps one KB number instead, which stops the duplicates.</p>
              <p className="mt-2 text-muted">The import keeps the newest published version as the article. A newer draft or in-review version waits on it as a change, like an edit made here. After that, every Release keeps a full copy of each article.</p>
            </Card>
          </div>
        </>
      ) : (
        <div className="grid gap-4 md:grid-cols-2">
          {([
            ["Entries follow articles", <>The chatbot KB is a shorter set of entries, written for students and parents. Each entry follows one KB Curation article{cb ? <> ({cb.entries} entries now)</> : null}. Categories and links shows which entry follows which article.</>, ["Open Chatbot KB", "/chatbot"]],
            ["Changes wait for review", <>When a followed article is published, changed or retired, the matching change waits in Chatbot review. Approve it, edit it first, or turn it down. Nothing changes in the chatbot KB until then.</>, ["Open Chatbot review", "/chatbot/review"]],
            ["Editing an entry yourself", <>View on one page shows the whole chatbot KB as one document. Edit any entry in place. Your own edit needs no review; it goes out with the next version you publish.</>, ["View on one page", "/chatbot/all"]],
            ["The chatbot's Word document", <>While the chatbot&apos;s Word document is still being edited, KB Curation checks it on a schedule. Changes made there are brought straight in and published as a new version, without review.</>, null],
            ["Versions", <>Publish saves the approved chatbot KB as a numbered version. Every version can be downloaded, including the exact Word file the live chatbot is given.</>, ["Open Publish", "/chatbot/publish"]],
            ["The switch", <>&quot;Chatbot uses KB Curation&quot; is on Chatbot → Publish, for admins. On: the live chatbot reads the latest published version at its next check (every minute), within a few minutes. Off: it answers from its own Word document.{cb ? <> It is <b>{cb.source.feed_on ? "on" : "off"}</b> now.</> : null}</>, ["Open Publish", "/chatbot/publish"]],
          ] as [string, ReactNode, [string, string] | null][]).map(([t, body, see]) => (
            <Card key={t} className="p-4 text-[13px] leading-relaxed">
              <p className="mb-1.5 text-sm font-semibold">{t}</p>
              <p>{body}</p>
              {see && <Link href={`/${bot}${see[1]}`} className="mt-2 inline-block text-xs font-medium text-ink underline">{see[0]} →</Link>}
            </Card>
          ))}
        </div>
      )}
    </Page>
  );
}
