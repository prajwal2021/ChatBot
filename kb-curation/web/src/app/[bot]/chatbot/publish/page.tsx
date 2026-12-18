"use client";
import { AlertTriangle, CheckCircle2, Download, Info, Rocket, ShieldCheck } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { API, api, useApi } from "@/lib/api";
import type { CbDraft, CbOverview, CbVersion } from "@/lib/cb";
import type { GateState } from "@/lib/gate";
import { useBot } from "@/components/shell";
import { ChangeList } from "@/components/changes";
import { Badge, Button, Card, Empty, ErrorNote, Loading, Page, PageHeader, Tabs, useToast } from "@/components/ui";
import { cn, dateTime } from "@/lib/utils";

type Kind = "all" | "added" | "modified" | "removed";

export default function ChatbotPublishPage() {
  const bot = useBot();
  const toast = useToast();
  const draft = useApi<CbDraft>(`/api/chatbots/${bot}/chatbot/draft`);
  const versions = useApi<CbVersion[]>(`/api/chatbots/${bot}/chatbot/versions`);
  const o = useApi<CbOverview>(`/api/chatbots/${bot}/chatbot/overview`);
  const gate = useApi<GateState>(`/api/chatbots/${bot}/release-check`, 5000);
  const g = gate.data;
  const blocked = !!g && g.required && !g.ok;
  const [override, setOverride] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [kind, setKind] = useState<Kind>("all");
  const [limit, setLimit] = useState(40);
  const d = draft.data;
  const admin = !!o.data?.is_admin;
  const src = o.data?.source;
  const [switching, setSwitching] = useState(false);
  const toggle = async () => {
    if (!src) return;
    const on = !src.feed_on;
    if (!window.confirm(on ? "Turn this on? The live chatbot will answer from the latest published version of this knowledge base instead of its Word document."
      : "Turn this off? The live chatbot goes back to answering from its own Word document.")) return;
    setSwitching(true);
    try {
      await api(`/api/chatbots/${bot}/chatbot/feed`, { method: "PUT", body: { on } });
      toast(on ? "On. The chatbot picks it up at its next check." : "Off. The chatbot goes back to its Word document at its next check.");
      o.reload();
    } catch (e) { toast((e as Error).message, true); } finally { setSwitching(false); }
  };

  const publish = async () => {
    setBusy(true);
    try {
      const v = await api<CbVersion>(`/api/chatbots/${bot}/chatbot/publish`, { body: { note, override: blocked ? override : "" } });
      toast(`Chatbot KB version ${v.number} is published`);
      setNote("");
      setOverride("");
      draft.reload();
      versions.reload();
      gate.reload();
    } catch (e) { toast((e as Error).message, true); } finally { setBusy(false); }
  };
  const summary = d ? [[d.counts.added, "new"], [d.counts.modified, "changed"], [d.counts.removed, "removed"]].filter(([n]) => n).map(([n, w]) => `${n} ${w}`).join(", ") : "";
  const shown = d?.changes.filter((c) => kind === "all" || c.change === kind) ?? [];

  return (
    <Page>
      <PageHeader title="Publish the chatbot KB" description="Saves the approved chatbot knowledge base as a numbered version." />
      {src && (
        <div className={cn("mb-5 flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border px-4 py-3 text-[13px]", src.feed_on ? "border-emerald-300 bg-emerald-50 text-emerald-950" : "border-blue-200 bg-blue-50 text-blue-900")}>
          <Info className="size-4 shrink-0" />
          <p className="min-w-0 flex-1">
            <b>{src.feed_on ? "The live chatbot answers from this knowledge base." : "The live chatbot answers from its own Word document."}</b>{" "}
            {src.feed_on ? "Each version you publish here reaches it at its next check (every minute), loaded within a few minutes."
              : src.feed_ready ? "Publishing here does not change what students see until the switch is turned on." : "The connection to the live chatbot is not set up on this server yet, so publishing here does not change what students see."}
          </p>
          {admin && src.feed_ready && (
            <label className="flex shrink-0 cursor-pointer items-center gap-2 font-medium">
              <span>Chatbot uses KB Curation</span>
              <button type="button" role="switch" aria-checked={src.feed_on} disabled={switching} onClick={toggle}
                className={cn("relative h-6 w-11 rounded-full transition-colors disabled:opacity-50", src.feed_on ? "bg-emerald-600" : "bg-neutral-300")}>
                <span className={cn("absolute top-0.5 size-5 rounded-full bg-white shadow transition-all", src.feed_on ? "left-[22px]" : "left-0.5")} />
              </button>
              <span className="w-6">{src.feed_on ? "On" : "Off"}</span>
            </label>
          )}
        </div>
      )}
      {draft.error && <ErrorNote>{draft.error}</ErrorNote>}
      {!d ? (!draft.error && <Loading />) : (
        <div className="grid grid-cols-[minmax(0,1fr)_320px] items-start gap-6">
          <div className="min-w-0">
            {d.changes.length === 0 ? (
              <Card>
                <Empty icon={<CheckCircle2 className="size-5" />} title={d.base_version ? `Everything approved is in version ${d.base_version}` : "Nothing to publish yet"}
                  action={d.waiting_review > 0 ? <Link href={`/${bot}/chatbot/review`}><Button variant="primary">Open Chatbot review ({d.waiting_review})</Button></Link>
                    : d.total > 0 ? <Link href={`/${bot}/chatbot/all`}><Button>See what the chatbot KB holds</Button></Link> : undefined}>
                  {d.total === 0 ? "Load the chatbot's document first." : "Approve changes in Chatbot review, then come back to publish a new version."}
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

            <h2 className="mb-2 mt-8 text-sm font-semibold">Version history</h2>
            {!versions.data ? <Loading /> : versions.data.length === 0 ? <p className="text-[13px] text-muted">No version published yet.</p> : (
              <Card className="divide-y divide-line">
                {versions.data.map((v, i) => (
                  <div key={v.id} className="flex items-center gap-4 px-5 py-3.5">
                    <span className={cn("flex size-9 shrink-0 items-center justify-center rounded-full text-xs font-semibold", i === 0 ? "bg-ink text-white" : "bg-neutral-100 text-neutral-600")}>v{v.number}</span>
                    <div className="min-w-0 flex-1">
                      <p className="flex items-center gap-2 text-[13px] font-medium"><span className="truncate">{v.note || `Version ${v.number}`}</span>{i === 0 && <Badge tone="green" dot className="shrink-0">Latest</Badge>}</p>
                      <p className="text-xs text-muted">{dateTime(v.created_at)} · {v.created_by} · {v.stats.total ?? 0} entries</p>
                    </div>
                    <div className="flex shrink-0 gap-1.5 text-xs">
                      {(["chatbot", "docx", "md", "json"] as const).map((f) => (
                        <a key={f} href={`${API}/api/chatbots/${bot}/chatbot/export?format=${f}&version=${v.number}`} target="_blank" rel="noreferrer"
                          title={f === "chatbot" ? "The exact Word file the live chatbot is given" : undefined}
                          className={cn("inline-flex items-center gap-1 rounded-lg border px-2 py-1 font-medium hover:bg-subtle", f === "chatbot" ? "border-emerald-300 text-emerald-800" : "border-line")}>
                          <Download className="size-3" />{f === "chatbot" ? "As the chatbot reads it" : f === "docx" ? "Word" : f === "md" ? "Markdown" : "JSON"}</a>
                      ))}
                    </div>
                  </div>
                ))}
              </Card>
            )}
          </div>

          <Card className="p-5">
            <p className="text-[11px] font-medium uppercase tracking-wider text-muted">Next version</p>
            <p className="mt-1 text-3xl font-semibold tracking-tight">v{d.next_version}</p>
            <p className="mt-2 text-[13px]">{summary || "No changes"}</p>
            <div className="mt-3 flex justify-between border-t border-line pt-3 text-[13px]"><span className="text-muted">Entries after publishing</span><span className="font-semibold tabular-nums">{d.total}</span></div>
            {d.waiting_review > 0 && (
              <p className="mt-3 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-900">{d.waiting_review} {d.waiting_review === 1 ? "change is" : "changes are"} still in <Link href={`/${bot}/chatbot/review`} className="underline">Chatbot review</Link> and {d.waiting_review === 1 ? "isn't" : "aren't"} included.</p>
            )}
            {g && g.required && d.changes.length > 0 && (
              <Link href={`/${bot}/chatbot/checks`} className={cn("mt-4 flex items-start gap-2 rounded-lg px-3 py-2 text-xs", g.ok ? "bg-emerald-50 text-emerald-900" : "bg-amber-50 text-amber-900")}>
                {g.ok ? <ShieldCheck className="mt-0.5 size-3.5 shrink-0" /> : <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />}
                <span><b>Release check:</b> {g.message} <span className="underline">{g.ok ? "See the check" : "Open the release check"}</span></span>
              </Link>
            )}
            <textarea className="mt-4 h-20 w-full resize-none rounded-[10px] border border-line px-3 py-2 text-[13px] outline-none placeholder:text-neutral-400 focus:border-neutral-400" placeholder="What is in this version? (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
            {blocked && d.changes.length > 0 ? (
              <>
                {/* the release check comes first: it publishes the version itself once it passes */}
                <Link href={`/${bot}/chatbot/checks`} className="mt-3 flex h-9 w-full items-center justify-center gap-2 rounded-[10px] bg-brand text-sm font-medium text-white hover:bg-brand-dark">
                  <ShieldCheck className="size-4" /> Go to the release check
                </Link>
                {admin && (
                  <details className="mt-3 text-xs">
                    <summary className="cursor-pointer text-muted">Publish without passing the check</summary>
                    <textarea className="mt-2 h-16 w-full resize-none rounded-[10px] border border-amber-300 px-3 py-2 text-[13px] outline-none placeholder:text-neutral-400 focus:border-amber-500"
                      placeholder="Why? (at least 10 characters, kept in History)" value={override} onChange={(e) => setOverride(e.target.value)} />
                    <Button className="mt-2 w-full" busy={busy} disabled={override.trim().length < 10} onClick={publish}>
                      <Rocket className="size-4" /> Publish version {d.next_version} anyway
                    </Button>
                  </details>
                )}
              </>
            ) : (
              <Button variant="primary" className="mt-3 w-full" busy={busy} disabled={!admin || d.changes.length === 0} onClick={publish}>
                <Rocket className="size-4" /> {d.changes.length === 0 ? "Nothing new to publish" : `Publish version ${d.next_version}`}
              </Button>
            )}
            <p className="mt-2 text-center text-xs text-muted">{admin ? "Creates a permanent, read-only version." : "Only admins and the owner of this knowledge base can publish."}</p>
          </Card>
        </div>
      )}
    </Page>
  );
}
