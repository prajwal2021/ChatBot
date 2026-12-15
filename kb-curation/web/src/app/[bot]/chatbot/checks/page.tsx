"use client";
import { AlertTriangle, CheckCircle2, CircleSlash, Loader2, Pencil, Play, Plus, ShieldCheck, XCircle } from "lucide-react";
import Link from "next/link";
import { Suspense, useState } from "react";
import { api, useApi } from "@/lib/api";
import type { GateQuestion, GateResult, GateRun, GateState } from "@/lib/gate";
import { runLabel, unclear } from "@/lib/gate";
import { useBot } from "@/components/shell";
import { Badge, Button, Card, Drawer, Empty, ErrorNote, inputCls, Label, Loading, Modal, Page, PageHeader, Tabs, useToast } from "@/components/ui";
import { cn, dateTime, plural } from "@/lib/utils";
import { useUrlState } from "@/lib/url-state";

export default function ReleaseCheckPage() {
  return <Suspense><Inner /></Suspense>;
}

function Inner() {
  const bot = useBot();
  const toast = useToast();
  const [tab, setTab] = useUrlState<"checks" | "questions">("tab", "checks");
  const [openRun, setOpenRun] = useUrlState("run");
  const st = useApi<GateState>(`/api/chatbots/${bot}/release-check`, 4000);
  const qs = useApi<GateQuestion[]>(`/api/chatbots/${bot}/release-check/questions`);
  const admin = !!useApi<{ is_admin: boolean }>("/api/me").data?.is_admin;
  const [busy, setBusy] = useState(false);
  const s = st.data;
  const active = qs.data?.filter((q) => q.active).length ?? 0;

  const run = async () => {
    setBusy(true);
    try {
      const runs = await api<GateRun[]>(`/api/chatbots/${bot}/release-check/runs`, { method: "POST" });
      toast(runs.length > 1 ? "Checking the live version first (the baseline), then the draft." : "Check started.");
      st.reload();
    } catch (e) { toast((e as Error).message, true); } finally { setBusy(false); }
  };

  return (
    <Page>
      <PageHeader title="Release check"
        description="Before a chatbot KB version is published, the chatbot answers these test questions with it, the way it would answer students, and each answer is compared with the live version. Publishing waits while answers that were right get worse."
        actions={admin && <Button variant="primary" busy={busy} disabled={!s?.configured || !!s?.running || active === 0} onClick={run}><Play className="size-4" /> {s?.changed ? "Check the draft" : "Check the live version"}</Button>} />
      {st.error && <ErrorNote>{st.error}</ErrorNote>}
      {s && <StateBanner s={s} bot={bot} />}
      <div className="mb-4 mt-6">
        <Tabs value={tab} onChange={setTab} items={[{ value: "checks", label: "Checks", count: s?.runs?.length }, { value: "questions", label: "Test questions", count: active }]} />
      </div>
      {tab === "checks" ? (
        !s ? <Loading /> : !s.runs?.length ? (
          <Card><Empty icon={<ShieldCheck className="size-5" />} title="No checks yet">{active ? "Run the first check: the live version is checked first, as the baseline." : "Add test questions first."}</Empty></Card>
        ) : (
          <Card className="divide-y divide-line">
            {s.runs.map((r) => <RunRow key={r.id} r={r} onOpen={() => setOpenRun(String(r.id))} />)}
          </Card>
        )
      ) : (
        <Questions bot={bot} qs={qs.data} error={qs.error} reload={() => { qs.reload(); st.reload(); }} />
      )}
      {openRun && <RunDrawer bot={bot} id={Number(openRun)} admin={admin} onClose={() => setOpenRun("")} onChanged={() => { st.reload(); qs.reload(); }} />}
    </Page>
  );
}

function StateBanner({ s, bot }: { s: GateState; bot: string }) {
  const r = s.running;
  if (!s.configured) return <Banner tone="blue" icon={<AlertTriangle className="size-4" />}>The release check isn&apos;t set up on this server: KB Curation needs the chatbot&apos;s address and feed token.</Banner>;
  if (r) return (
    <Banner tone="blue" icon={<Loader2 className="size-4 animate-spin" />}>
      <b>Checking {runLabel(r).toLowerCase()}:</b> {r.done} of {r.total} questions answered. Each answer uses the whole KB, so this takes a few minutes.
      <Progress done={r.done} total={r.total} />
    </Banner>
  );
  const tone = !s.required ? "blue" : s.ok ? "green" : "amber";
  return (
    <Banner tone={tone} icon={s.ok ? <CheckCircle2 className="size-4" /> : <AlertTriangle className="size-4" />}>
      <b>{s.message}</b>{" "}
      {!s.required && s.questions === 0 ? "Add test questions to turn it on." : s.changed ? <>The draft is what <Link href={`/${bot}/chatbot/publish`} className="underline">Publish</Link> would send to the chatbot.</> : `The live chatbot answers from version ${s.live_version ?? "—"}.`}
    </Banner>
  );
}

function Banner({ tone, icon, children }: { tone: "green" | "amber" | "blue"; icon: React.ReactNode; children: React.ReactNode }) {
  const c = { green: "border-emerald-300 bg-emerald-50 text-emerald-950", amber: "border-amber-300 bg-amber-50 text-amber-950", blue: "border-blue-200 bg-blue-50 text-blue-900" }[tone];
  return <div className={cn("flex items-start gap-3 rounded-xl border px-4 py-3 text-[13px]", c)}><span className="mt-0.5 shrink-0">{icon}</span><div className="min-w-0 flex-1">{children}</div></div>;
}

function Progress({ done, total }: { done: number; total: number }) {
  return <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-blue-100"><div className="h-full rounded-full bg-blue-500 transition-all" style={{ width: `${total ? (100 * done) / total : 0}%` }} /></div>;
}

function RunRow({ r, onOpen }: { r: GateRun; onOpen: () => void }) {
  return (
    <button onClick={onOpen} className="flex w-full items-center gap-4 px-5 py-3.5 text-left hover:bg-subtle">
      <span className={cn("flex size-9 shrink-0 items-center justify-center rounded-full", r.status === "running" ? "bg-blue-50 text-blue-600" : r.status === "failed" ? "bg-orange-50 text-orange-600" : r.regressions ? "bg-amber-50 text-amber-600" : "bg-emerald-50 text-emerald-600")}>
        {r.status === "running" ? <Loader2 className="size-4 animate-spin" /> : r.status === "failed" ? <CircleSlash className="size-4" /> : r.regressions ? <AlertTriangle className="size-4" /> : <CheckCircle2 className="size-4" />}
      </span>
      <div className="min-w-0 flex-1">
        <p className="text-[13px] font-medium">{runLabel(r)}</p>
        <p className="text-xs text-muted">{dateTime(r.started_at)} · {r.started_by}{r.status === "failed" && r.error ? ` · ${r.error}` : ""}</p>
      </div>
      {r.status === "done" && (
        <div className="flex shrink-0 items-center gap-1.5">
          <Badge tone="green">{r.passed} of {r.total} pass</Badge>
          {r.regressions > 0 && <Badge tone="amber">{r.regressions} got worse</Badge>}
          {r.fixed > 0 && <Badge tone="blue">{r.fixed} fixed</Badge>}
          {r.unclear > 0 && <Badge tone="amber">{r.unclear} to look at</Badge>}
          {r.unjudged > 0 && <Badge tone="outline">{r.unjudged} not judged</Badge>}
        </div>
      )}
      {r.status === "running" && <span className="text-xs text-muted">{r.total ? `${r.done} of ${r.total}` : "Waiting for the live version's check"}</span>}
    </button>
  );
}

type Filter = "all" | "worse" | "look" | "failing" | "fixed";

function RunDrawer({ bot, id, admin, onClose, onChanged }: { bot: string; id: number; admin: boolean; onClose: () => void; onChanged: () => void }) {
  const toast = useToast();
  const [judging, setJudging] = useState(false);
  const rejudge = async () => {
    setJudging(true);
    try {
      await api(`/api/chatbots/${bot}/release-check/runs/${id}/rejudge`, { method: "POST" });
      toast("Judged again");
      run.reload();
      onChanged();
    } catch (e) { toast((e as Error).message, true); } finally { setJudging(false); }
  };
  const run = useApi<GateRun>(`/api/chatbots/${bot}/release-check/runs/${id}`, 5000);
  const [filter, setFilter] = useState<Filter>("all");
  const r = run.data;
  const results = r?.results ?? [];
  const worse = results.filter((x) => x.was === true && x.pass === false);
  const failing = results.filter((x) => x.pass === false);
  const fixed = results.filter((x) => x.was === false && x.pass === true);
  const look = results.filter(unclear);
  const shown = filter === "worse" ? worse : filter === "look" ? look : filter === "failing" ? failing : filter === "fixed" ? fixed : [...results].sort((a, b) => rank(a) - rank(b));
  const accept = async (x: GateResult) => {
    if (!window.confirm("Use this new answer as the reference for this question? Do this when the KB changed on purpose.")) return;
    try {
      await api(`/api/chatbots/${bot}/release-check/runs/${id}/accept/${x.qid}`, { method: "POST" });
      toast("Accepted as the new reference");
      run.reload();
      onChanged();
    } catch (e) { toast((e as Error).message, true); }
  };
  return (
    <Drawer title={r ? runLabel(r) : "Check"} subtitle={r ? `${dateTime(r.started_at)} · ${r.started_by}` : undefined} onClose={onClose}>
      {!r ? <Loading /> : r.status === "running" ? (
        <div className="text-[13px] text-muted"><p>{r.done} of {r.total} questions answered so far.</p><Progress done={r.done} total={r.total} /></div>
      ) : r.status === "failed" ? <ErrorNote>{r.error || "The check didn't finish."}</ErrorNote> : (
        <>
          <div className="mb-4 grid grid-cols-4 gap-2 text-center">
            <Stat n={r.passed} label="pass" tone="text-emerald-700" />
            <Stat n={r.failed} label="fail" tone="text-orange-700" />
            <Stat n={r.regressions} label="got worse" tone="text-amber-700" />
            <Stat n={r.fixed} label="fixed" tone="text-blue-700" />
          </div>
          {admin && (
            <div className="mb-3 flex items-center justify-between gap-3 text-xs text-muted">
              <span>The AI judges each saved answer against today&apos;s reference. Judging again doesn&apos;t ask the chatbot again.</span>
              <Button size="sm" busy={judging} onClick={rejudge}>Judge again</Button>
            </div>
          )}
          {r.baseline_id == null && r.target === "draft" && <p className="mb-3 text-xs text-muted">There was no check of the live version to compare with, so nothing counts as worse.</p>}
          <Tabs value={filter} onChange={setFilter} className="mb-3" items={[{ value: "all", label: "All", count: results.length }, { value: "worse", label: "Got worse", count: worse.length }, { value: "look", label: "To look at", count: look.length }, { value: "failing", label: "Failing", count: failing.length }, { value: "fixed", label: "Fixed", count: fixed.length }]} />
          <div className="space-y-2">
            {shown.map((x) => <ResultCard key={x.qid} x={x} onAccept={x.pass !== true && x.answer ? () => accept(x) : undefined} />)}
            {shown.length === 0 && <p className="py-6 text-center text-[13px] text-muted">None.</p>}
          </div>
        </>
      )}
    </Drawer>
  );
}

const rank = (x: GateResult) => (x.was === true && x.pass === false ? 0 : unclear(x) ? 1 : x.pass === false ? 2 : 3);

function Stat({ n, label, tone }: { n: number; label: string; tone: string }) {
  return <div className="rounded-xl border border-line py-2"><p className={cn("text-xl font-semibold tabular-nums", tone)}>{n}</p><p className="text-xs text-muted">{label}</p></div>;
}

function ResultCard({ x, onAccept }: { x: GateResult; onAccept?: () => void }) {
  const worse = x.was === true && x.pass === false;
  return (
    <div className={cn("rounded-xl border px-4 py-3", worse ? "border-amber-300 bg-amber-50/40" : "border-line")}>
      <div className="flex items-start gap-2">
        {x.pass === true ? <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-emerald-600" /> : x.pass === false ? <XCircle className="mt-0.5 size-4 shrink-0 text-orange-600" /> : <CircleSlash className="mt-0.5 size-4 shrink-0 text-neutral-400" />}
        <div className="min-w-0 flex-1">
          <p className="text-[13px] font-medium">{x.question}</p>
          <p className="mt-0.5 text-xs text-muted">{x.reason}</p>
        </div>
        <div className="flex shrink-0 gap-1">
          {worse && <Badge tone="amber">Got worse</Badge>}
          {!worse && unclear(x) && <Badge tone="amber">To look at</Badge>}
          {x.was === false && x.pass === true && <Badge tone="blue">Fixed</Badge>}
          {x.expect === "decline" && <Badge tone="outline">Should decline</Badge>}
          {x.accepted && <Badge tone="green">Accepted</Badge>}
          {x.varies && <Badge tone="outline">Varies</Badge>}
          {x.varies_on_both && <Badge tone="outline">Unstable on both</Badge>}
        </div>
      </div>
      <details className="mt-2 text-[13px]">
        <summary className="cursor-pointer text-xs font-medium text-neutral-600">Answer{x.expect === "answer" ? " and reference" : ""}</summary>
        <p className="mt-2 text-[11px] font-medium uppercase tracking-wider text-muted">Answer with this version</p>
        <p className="whitespace-pre-wrap">{x.answer || x.error || "—"}</p>
        {x.varies && x.first_answer && <><p className="mt-3 text-[11px] font-medium uppercase tracking-wider text-muted">First answer (failed)</p><p className="whitespace-pre-wrap text-neutral-600">{x.first_answer}</p></>}
        {x.expect === "answer" && <><p className="mt-3 text-[11px] font-medium uppercase tracking-wider text-muted">Reference</p><p className="whitespace-pre-wrap text-neutral-600">{x.reference}</p></>}
        {onAccept && <Button size="sm" className="mt-3" onClick={onAccept}>Use this answer as the reference</Button>}
      </details>
    </div>
  );
}

function Questions({ bot, qs, error, reload }: { bot: string; qs?: GateQuestion[]; error?: string | null; reload: () => void }) {
  const toast = useToast();
  const [editing, setEditing] = useState<GateQuestion | "new" | null>(null);
  const [show, setShow] = useState<"active" | "off">("active");
  if (error) return <ErrorNote>{error}</ErrorNote>;
  if (!qs) return <Loading />;
  const list = qs.filter((q) => (show === "active" ? q.active : !q.active));
  const toggle = async (q: GateQuestion) => {
    try {
      await api(`/api/chatbots/${bot}/release-check/questions/${q.id}`, { method: "PATCH", body: { active: !q.active } });
      reload();
    } catch (e) { toast((e as Error).message, true); }
  };
  return (
    <>
      <div className="mb-3 flex items-center justify-between">
        <Tabs value={show} onChange={setShow} items={[{ value: "active", label: "In use", count: qs.filter((q) => q.active).length }, { value: "off", label: "Turned off", count: qs.filter((q) => !q.active).length }]} />
        <Button onClick={() => setEditing("new")}><Plus className="size-4" /> Add a question</Button>
      </div>
      <p className="mb-3 text-xs text-muted">Every question is answered with the whole KB, so each one adds to the cost of a check. {plural(qs.filter((q) => q.active).length, "question")} in use.</p>
      {list.length === 0 ? <Card><Empty icon={<ShieldCheck className="size-5" />} title={show === "active" ? "No test questions" : "None turned off"}>{show === "active" ? "Add questions people really ask, with what a good answer says." : undefined}</Empty></Card> : (
        <Card className="divide-y divide-line">
          {list.map((q) => (
            <div key={q.id} className="flex items-start gap-3 px-5 py-3">
              <div className="min-w-0 flex-1">
                <p className="text-[13px] font-medium">{q.question}</p>
                <p className="mt-0.5 line-clamp-2 text-xs text-muted">{q.expect === "decline" ? "Should say it can't help, or refer the person elsewhere." : q.reference}</p>
                <p className="mt-1 text-[11px] text-neutral-400">{q.source}{q.created_by ? ` · ${q.created_by}` : ""}</p>
              </div>
              {q.expect === "decline" && <Badge tone="outline">Should decline</Badge>}
              <Button size="sm" variant="ghost" onClick={() => setEditing(q)} aria-label="Edit"><Pencil className="size-3.5" /></Button>
              <Button size="sm" variant="ghost" onClick={() => toggle(q)}>{q.active ? "Turn off" : "Turn on"}</Button>
            </div>
          ))}
        </Card>
      )}
      {editing && <QuestionModal bot={bot} q={editing === "new" ? null : editing} onClose={() => setEditing(null)} onDone={() => { setEditing(null); reload(); }} />}
    </>
  );
}

function QuestionModal({ bot, q, onClose, onDone }: { bot: string; q: GateQuestion | null; onClose: () => void; onDone: () => void }) {
  const toast = useToast();
  const [f, setF] = useState({ question: q?.question ?? "", expect: q?.expect ?? "answer", reference: q?.reference ?? "", note: q?.note ?? "" });
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      await api(`/api/chatbots/${bot}/release-check/questions${q ? `/${q.id}` : ""}`, { method: q ? "PATCH" : "POST", body: f });
      toast(q ? "Question saved" : "Question added");
      onDone();
    } catch (e) { toast((e as Error).message, true); } finally { setBusy(false); }
  };
  return (
    <Modal title={q ? "Edit the test question" : "Add a test question"} width="max-w-xl" onClose={onClose}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} disabled={!f.question.trim() || (f.expect === "answer" && !f.reference.trim())} onClick={save}>Save</Button></>}>
      <div className="space-y-4">
        <div><Label>Question</Label><input autoFocus className={inputCls} value={f.question} onChange={(e) => setF({ ...f, question: e.target.value })} placeholder="As a student or parent would ask it" /></div>
        <div>
          <Label>A good answer</Label>
          <select className={inputCls} value={f.expect} onChange={(e) => setF({ ...f, expect: e.target.value as "answer" | "decline" })}>
            <option value="answer">Answers it, as the reference below does</option>
            <option value="decline">Says it can&apos;t help, or refers the person elsewhere</option>
          </select>
        </div>
        {f.expect === "answer" && (
          <div>
            <Label>Reference: what a good answer says</Label>
            <textarea className={cn(inputCls, "h-36 py-2")} value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} placeholder="The facts it must give: dates, fees, links, who to contact" />
          </div>
        )}
        <div><Label>Note (optional)</Label><input className={inputCls} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /></div>
      </div>
    </Modal>
  );
}
