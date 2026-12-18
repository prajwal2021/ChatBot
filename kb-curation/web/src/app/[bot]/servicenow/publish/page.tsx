"use client";
import { AlertTriangle, CheckCircle2, Info, Rocket } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { api, useApi, type Change } from "@/lib/api";
import type { SnVersion } from "@/lib/sn";
import { useBot } from "@/components/shell";
import { ChangeList } from "@/components/changes";
import { Badge, Button, Card, Empty, ErrorNote, Loading, Page, PageHeader, Tabs, useToast } from "@/components/ui";
import { cn, dateTime, plural } from "@/lib/utils";
import { useMe } from "@/lib/me";

type Draft = { base_version: number | null; next_version: number; changes: Change[]; counts: { added: number; modified: number; removed: number }; total: number; waiting_review: number };
type Kind = "all" | "added" | "modified" | "removed";
type Feed = { direct: boolean; feed_on: boolean; feed_ready: boolean; version: number | null; entries: number; is_admin: boolean };
type RetireCheck = { retired: number; subject: string[]; still_published: { id: number; number: string | null; title: string; category: string; status: string }[] };

export default function SnPublishPage() {
  const bot = useBot();
  const toast = useToast();
  const draft = useApi<Draft>(`/api/chatbots/${bot}/servicenow/draft`);
  const versions = useApi<SnVersion[]>(`/api/chatbots/${bot}/servicenow/versions`);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [kind, setKind] = useState<Kind>("all");
  const viewOnly = !!useMe().data?.kb_view_only;
  const [limit, setLimit] = useState(40);
  const d = draft.data;
  const feed = useApi<Feed>(`/api/chatbots/${bot}/chatbot/feed`);
  const retireCheck = useApi<RetireCheck>(`/api/chatbots/${bot}/servicenow/retire-check`);
  const rc = retireCheck.data;
  const f = feed.data?.direct ? feed.data : null;        // only a chatbot that reads the release itself has its switch here
  const [switching, setSwitching] = useState(false);
  const toggle = async () => {
    if (!f) return;
    const on = !f.feed_on;
    if (!window.confirm(on ? "Turn this on? The live chatbot will answer from the latest release, and take each new release at its next check."
      : "Turn this off? The live chatbot keeps what it has now and stops taking new releases.")) return;
    setSwitching(true);
    try {
      await api(`/api/chatbots/${bot}/chatbot/feed`, { method: "PUT", body: { on } });
      toast(on ? "On. The chatbot picks up the latest release at its next check." : "Off. The chatbot keeps what it has.");
      feed.reload();
    } catch (e) { toast((e as Error).message, true); } finally { setSwitching(false); }
  };

  const publish = async () => {
    setBusy(true);
    try {
      const v = await api<SnVersion>(`/api/chatbots/${bot}/servicenow/publish`, { body: { note } });
      toast(`ServiceNow version ${v.number} is released`);
      setNote("");
      draft.reload();
      versions.reload();
      feed.reload();
      retireCheck.reload();
    } catch (e) { toast((e as Error).message, true); } finally { setBusy(false); }
  };
  const summary = d ? [[d.counts.added, "new"], [d.counts.modified, "changed"], [d.counts.removed, "removed"]].filter(([n]) => n).map(([n, w]) => `${n} ${w}`).join(", ") : "";
  const shown = d?.changes.filter((c) => kind === "all" || c.change === kind) ?? [];

  return (
    <Page>
      <PageHeader title="Release a version" description={f ? "Saves the whole knowledge base as a numbered version. The live chatbot answers from the latest one."
        : "Saves the whole knowledge base as a numbered version, with every article labeled."} />
      {rc && rc.still_published.length > 0 && (
        <Card className="mb-5 border-amber-300 bg-amber-50/60 p-4 text-[13px] text-amber-950">
          <p className="flex items-start gap-2 font-medium">
            <AlertTriangle className="mt-0.5 size-4 shrink-0" />
            <span>
              {plural(rc.retired, "article")} about {rc.subject.map((w) => `“${w}”`).join(", ")} {rc.retired === 1 ? "was" : "were"} retired in the last two weeks,
              but {plural(rc.still_published.length, "published article")} look{rc.still_published.length === 1 ? "s" : ""} like the same subject.
              The chatbot still answers from {rc.still_published.length === 1 ? "it" : "them"} after this release.
            </span>
          </p>
          <ul className="mt-2 max-h-48 list-disc space-y-0.5 overflow-auto pl-10">
            {rc.still_published.slice(0, 40).map((a) => (
              <li key={a.id}><Link href={`/${bot}/servicenow/article/${a.id}`} className="underline">{a.number ? `${a.number} · ` : ""}{a.title}</Link>
                <span className="text-amber-800"> · {a.category}{a.status === "pending_retirement" ? " · pending retirement" : ""}</span></li>
            ))}
          </ul>
          {rc.subject[0] && (
            <p className="mt-2"><Link href={`/${bot}/servicenow/kb?q=${encodeURIComponent(rc.subject[0])}`} className="font-medium underline">Find them in the knowledge base</Link> to retire them too, or ignore this if they should stay.</p>
          )}
        </Card>
      )}
      {f && (
        <div className={cn("mb-5 flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border px-4 py-3 text-[13px]", f.feed_on ? "border-emerald-300 bg-emerald-50 text-emerald-950" : "border-blue-200 bg-blue-50 text-blue-900")}>
          <Info className="size-4 shrink-0" />
          <p className="min-w-0 flex-1">
            <b>{f.feed_on ? "The live chatbot answers from the latest release." : "The live chatbot is not taking releases."}</b>{" "}
            {f.version ? `Release ${f.version} gives it ${f.entries.toLocaleString()} articles: everything published that isn't Internal only. ` : "Nothing is released yet. "}
            {f.feed_on ? "Each new release reaches it at its next check (every minute), loaded within a few minutes."
              : f.feed_ready ? "It keeps what it has until the switch is turned on." : "The connection to the live chatbot is not set up on this server yet."}
          </p>
          {f.is_admin && f.feed_ready && (
            <label className="flex shrink-0 cursor-pointer items-center gap-2 font-medium">
              <span>Chatbot uses this knowledge base</span>
              <button type="button" role="switch" aria-checked={f.feed_on} disabled={switching} onClick={toggle}
                className={cn("relative h-6 w-11 rounded-full transition-colors disabled:opacity-50", f.feed_on ? "bg-emerald-600" : "bg-neutral-300")}>
                <span className={cn("absolute top-0.5 size-5 rounded-full bg-white shadow transition-all", f.feed_on ? "left-[22px]" : "left-0.5")} />
              </button>
              <span className="w-6">{f.feed_on ? "On" : "Off"}</span>
            </label>
          )}
        </div>
      )}
      {draft.error && <ErrorNote>{draft.error}</ErrorNote>}
      {!d ? (!draft.error && <Loading />) : (
        <div className="grid grid-cols-[1fr_320px] items-start gap-6">
          <div className="min-w-0">
            {d.changes.length === 0 ? (
              <Card>
                <Empty icon={<CheckCircle2 className="size-5" />} title={d.base_version ? `Everything published is in version ${d.base_version}` : "Nothing published yet"} action={d.waiting_review > 0 && <Link href={`/${bot}/servicenow`}><Button variant="primary">Open To do ({d.waiting_review})</Button></Link>}>
                  {d.base_version ? "Publish or retire articles in To do, then come back to release a new version." : "Publish articles in To do, then come back to release the first version."}
                </Empty>
              </Card>
            ) : (
              <>
                <div className="mb-3 flex items-center justify-between">
                  <Tabs value={kind} onChange={(v) => { setKind(v); setLimit(40); }} items={[{ value: "all", label: "All changes", count: d.changes.length }, { value: "added", label: "Added", count: d.counts.added }, { value: "modified", label: "Modified", count: d.counts.modified }, { value: "removed", label: "Removed", count: d.counts.removed }]} />
                  <span className="text-xs text-muted">{d.base_version ? `Compared with version ${d.base_version}` : "First version"}</span>
                </div>
                <ChangeList changes={shown.slice(0, limit)} openFirst={d.changes.length > 12 ? 0 : 3} />
                {shown.length > limit && <button onClick={() => setLimit((l) => l + 100)} className="mt-3 w-full rounded-xl border border-line py-2.5 text-[13px] font-medium text-neutral-600 hover:bg-subtle">Show more ({shown.length - limit} remaining)</button>}
              </>
            )}

            <h2 className="mb-3 mt-10 font-semibold">Version history</h2>
            <Card className="divide-y divide-line">
              {!versions.data?.length && <p className="px-5 py-8 text-center text-sm text-muted">No versions released yet.</p>}
              {versions.data?.map((v, i) => (
                <Link key={v.id} href={`/${bot}/servicenow/publish/${v.number}`} className="flex items-center gap-4 px-5 py-3.5 hover:bg-subtle">
                  <span className={cn("flex size-9 shrink-0 items-center justify-center rounded-full text-xs font-semibold", i === 0 ? "bg-ink text-white" : "bg-neutral-100 text-neutral-600")}>v{v.number}</span>
                  <div className="min-w-0 flex-1">
                    <p className="flex items-center gap-2 text-[13px] font-medium">{v.note || `Version ${v.number}`} {i === 0 && <Badge tone="green" dot>Latest</Badge>}</p>
                    <p className="text-xs text-muted">{dateTime(v.created_at)} · {v.created_by} · {plural(v.stats.total ?? 0, "article")}</p>
                  </div>
                  <span className="flex gap-2 font-mono text-xs tabular-nums">
                    {!!v.stats.added && <span className="text-emerald-600">+{v.stats.added}</span>}
                    {!!v.stats.modified && <span className="text-amber-600">~{v.stats.modified}</span>}
                    {!!v.stats.removed && <span className="text-red-600">−{v.stats.removed}</span>}
                  </span>
                </Link>
              ))}
            </Card>
          </div>

          <Card className="sticky top-8 p-5">
            <p className="text-xs font-medium uppercase tracking-wider text-neutral-400">Next version</p>
            <p className="mt-1 text-3xl font-semibold tracking-tight">v{d.next_version}</p>
            <div className="mt-4 space-y-2 text-[13px]">
              <p className="text-neutral-700">{summary || "No changes"}</p>
              <div className="flex justify-between border-t border-line pt-2"><span className="text-muted">Total after release</span><b className="tabular-nums">{d.total.toLocaleString()}</b></div>
            </div>
            {d.waiting_review > 0 && (
              <div className="mt-4 flex gap-2 rounded-xl bg-amber-50 px-3 py-2.5 text-xs text-amber-900">
                <AlertTriangle className="mt-px size-3.5 shrink-0" />
                <span>{plural(d.waiting_review, "article is", "articles are")} still in <Link href={`/${bot}/servicenow`} className="font-medium underline">To do</Link> and aren&apos;t included.</span>
              </div>
            )}
            {viewOnly ? <p className="mt-4 rounded-xl bg-subtle px-3 py-2.5 text-xs text-muted">View only: an admin or the owner of this knowledge base releases it.</p> : <>
            <textarea className="mt-4 h-20 w-full resize-none rounded-[10px] border border-line p-2.5 text-[13px] outline-none placeholder:text-neutral-400 focus:border-neutral-400" placeholder="What is in this version? (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
            <Button variant="primary" className="mt-3 w-full" busy={busy} disabled={d.changes.length === 0} onClick={publish}>{d.changes.length === 0 ? (d.base_version ? `Nothing new since version ${d.base_version}` : "Nothing to release yet") : <><Rocket className="size-4" /> Release version {d.next_version}</>}</Button>
            <p className="mt-2.5 text-center text-xs text-muted">Creates a permanent, read-only version.</p>
            </>}
          </Card>
        </div>
      )}
    </Page>
  );
}

