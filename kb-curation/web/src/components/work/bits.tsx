"use client";
/* Worklog's building blocks: type and priority icons, the status picker, people, issue cards and rows, the
   Create issue form, and the full issue view (used in the drawer on boards and on the issue's own page). */
import { AlertCircle, ArrowDown, ArrowUp, Bookmark, Bug, CheckSquare, ChevronDown, ChevronsDown, ChevronsUp, Clock, Equal, ExternalLink, Gavel, HelpCircle, Lightbulb, Link2, Loader2, MessageSquare, Pencil, Trash2, Undo2, Zap } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { api, useApi } from "@/lib/api";
import { ago, cn } from "@/lib/utils";
import { describe, day, minutes, ORIGIN, PRIORITIES, STATUS_LABEL, STATUS_ORDER, STATUS_TONE, TYPE_LABEL, TYPES, type Issue, type IssueFull, type IssueType, type ProjectFull, type StatusId } from "@/lib/work";
import { Avatar, Button, Drawer, inputCls, Label, Loading, Modal, useToast } from "@/components/ui";
import { useWork } from "./shell";

// ── small pieces ─────────────────────────────────────────────────────────────

const TYPE_ICON: Record<IssueType, { icon: typeof Bug; bg: string }> = {
  epic: { icon: Zap, bg: "bg-violet-600" }, story: { icon: Bookmark, bg: "bg-emerald-600" }, task: { icon: CheckSquare, bg: "bg-sky-600" },
  bug: { icon: Bug, bg: "bg-orange-600" }, subtask: { icon: CheckSquare, bg: "bg-sky-400" }, idea: { icon: Lightbulb, bg: "bg-amber-500" },
  question: { icon: HelpCircle, bg: "bg-cyan-600" }, decision: { icon: Gavel, bg: "bg-slate-600" },
};
export function TypeIcon({ type, className }: { type: IssueType; className?: string }) {
  const t = TYPE_ICON[type] ?? TYPE_ICON.task;
  return <span title={TYPE_LABEL[type]} className={cn("grid size-4 shrink-0 place-items-center rounded-[4px] text-white", t.bg, className)}><t.icon className="size-2.5" strokeWidth={2.6} /></span>;
}

const PRI = [
  { icon: ChevronsDown, c: "text-sky-500" }, { icon: ArrowDown, c: "text-sky-500" }, { icon: Equal, c: "text-amber-500" },
  { icon: ArrowUp, c: "text-orange-500" }, { icon: ChevronsUp, c: "text-orange-600" },
];
export function PriorityIcon({ p, className }: { p: number; className?: string }) {
  const x = PRI[p] ?? PRI[2];
  return <x.icon aria-label={`${PRIORITIES[p]} priority`} className={cn("size-4 shrink-0", x.c, className)} strokeWidth={2.4} />;
}

export function StatusPill({ status, className }: { status: StatusId; className?: string }) {
  return <span className={cn("inline-flex h-[22px] items-center rounded-md px-2 text-[11px] font-semibold uppercase tracking-wide whitespace-nowrap", STATUS_TONE[status], className)}>{STATUS_LABEL[status]}</span>;
}

/** The status as a button that opens the workflow; picking one moves the issue. */
export function StatusPicker({ status, onChange, disabled }: { status: StatusId; onChange: (s: StatusId) => void; disabled?: boolean }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const h = (e: MouseEvent) => ref.current && !ref.current.contains(e.target as Node) && setOpen(false);
    window.addEventListener("mousedown", h);
    return () => window.removeEventListener("mousedown", h);
  }, []);
  return (
    <div className="relative" ref={ref}>
      <button disabled={disabled} onClick={() => setOpen((o) => !o)} className={cn("inline-flex h-8 items-center gap-1 rounded-lg px-2.5 text-[12px] font-semibold uppercase tracking-wide", STATUS_TONE[status], !disabled && "hover:brightness-95")}>
        {STATUS_LABEL[status]} {!disabled && <ChevronDown className="size-3.5" />}
      </button>
      {open && (
        <div className="rise absolute left-0 top-full z-30 mt-1 w-44 rounded-xl border border-line bg-white p-1 shadow-lg">
          {STATUS_ORDER.map((s) => (
            <button key={s} onClick={() => { setOpen(false); if (s !== status) onChange(s); }} className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left hover:bg-neutral-100">
              <StatusPill status={s} />
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export function Person({ id, name, size = "sm" }: { id: number | null; name: string | null; size?: "sm" | "md" }) {
  if (!id || !name) return <span title="Unassigned" className={cn("grid shrink-0 place-items-center rounded-full border border-dashed border-neutral-300 text-neutral-400", size === "sm" ? "size-6 text-[10px]" : "size-8 text-xs")}>?</span>;
  return <span title={name}><Avatar id={id} name={name} className={size === "sm" ? "size-6 text-[10px]" : ""} /></span>;
}

export function PersonSelect({ value, onChange, people, allowNone = true, className }: { value: number | null; onChange: (v: number | null) => void; people: { id: number; name: string }[]; allowNone?: boolean; className?: string }) {
  return (
    <select className={cn(inputCls, className)} value={value ?? ""} onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null)}>
      {allowNone && <option value="">Unassigned</option>}
      {people.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
    </select>
  );
}

/** A card on the board, draggable. */
export function IssueCard({ it, onOpen, dragging }: { it: Issue; onOpen: () => void; dragging?: (id: number | null) => void }) {
  const overdue = it.due && it.category !== "done" && new Date(`${it.due}T23:59:59`) < new Date();
  return (
    <div draggable={!!dragging} onDragStart={(e) => { e.dataTransfer.setData("text/plain", String(it.id)); dragging?.(it.id); }} onDragEnd={() => dragging?.(null)}
      onClick={onOpen} className="group cursor-pointer rounded-lg border border-line bg-white p-2.5 shadow-[0_1px_0_rgba(0,0,0,0.04)] hover:border-neutral-300 hover:shadow-sm">
      <p className={cn("text-[13px] leading-snug", it.status === "dropped" && "line-through text-muted")}>{it.title}</p>
      {!!it.labels.length && <div className="mt-1.5 flex flex-wrap gap-1">{it.labels.slice(0, 3).map((l) => <span key={l} className="rounded bg-neutral-100 px-1.5 text-[10px] font-medium uppercase text-neutral-600">{l}</span>)}</div>}
      <div className="mt-2 flex items-center gap-1.5">
        <TypeIcon type={it.type} />
        <span className={cn("text-[11px] font-medium text-muted", it.category === "done" && "line-through")}>{it.key}</span>
        {it.due && <span className={cn("text-[11px]", overdue ? "font-semibold text-orange-600" : "text-muted")}>· {day(it.due)}</span>}
        <span className="flex-1" />
        {it.points != null && <span className="rounded-full bg-neutral-100 px-1.5 text-[11px] font-semibold tabular-nums text-neutral-600">{it.points}</span>}
        <PriorityIcon p={it.priority} />
        <Person id={it.assignee_id} name={it.assignee} />
      </div>
    </div>
  );
}

/** One line in a list (backlog, navigator, my work). */
export function IssueRow({ it, onOpen, right, drag }: { it: Issue; onOpen: () => void; right?: ReactNode; drag?: { onDragStart: () => void; onDragEnd: () => void } }) {
  return (
    <div draggable={!!drag} onDragStart={(e) => { e.dataTransfer.setData("text/plain", String(it.id)); drag?.onDragStart(); }} onDragEnd={drag?.onDragEnd}
      onClick={onOpen} className="group flex cursor-pointer items-center gap-2.5 border-b border-line bg-white px-3 py-2 last:border-b-0 hover:bg-subtle">
      <TypeIcon type={it.type} />
      <span className={cn("w-[74px] shrink-0 text-[12px] font-medium text-muted", it.category === "done" && "line-through")}>{it.key}</span>
      <span className={cn("min-w-0 flex-1 truncate text-[13px]", it.status === "dropped" && "line-through text-muted")}>{it.title}</span>
      {!!it.labels.length && <span className="hidden shrink-0 gap-1 md:flex">{it.labels.slice(0, 2).map((l) => <span key={l} className="rounded bg-neutral-100 px-1.5 text-[10px] font-medium uppercase text-neutral-600">{l}</span>)}</span>}
      {right}
      <StatusPill status={it.status} />
      {it.points != null && <span className="w-6 rounded-full bg-neutral-100 text-center text-[11px] font-semibold tabular-nums text-neutral-600">{it.points}</span>}
      <PriorityIcon p={it.priority} />
      <Person id={it.assignee_id} name={it.assignee} />
    </div>
  );
}

// ── create ───────────────────────────────────────────────────────────────────

export function CreateIssue({ projectId, preset, onClose, onDone }: { projectId?: number; preset?: Record<string, unknown>; onClose: () => void; onDone: (key: string) => void }) {
  const { projects, meta } = useWork();
  const editable = (projects ?? []).filter((p) => p.can_edit && p.status !== "archived");
  const [picked, setPid] = useState<number | null>(projectId ?? null);
  const pid = picked ?? editable[0]?.id ?? null;
  const proj = useApi<ProjectFull>(pid ? `/api/work/projects/${pid}` : null);
  const [f, setF] = useState({ type: "task", title: "", description: "", assignee_id: null as number | null, priority: 2, points: "", due: "",
    sprint_id: "", epic_id: "", parent_id: "", labels: "", status: "todo", ...(preset as object) });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [more, setMore] = useState(false);
  const save = async () => {
    if (!pid) return;
    setBusy(true);
    setErr("");
    try {
      const body: Record<string, unknown> = { title: f.title, type: f.type, description: f.description, assignee_id: f.assignee_id, priority: f.priority, status: f.status,
        labels: f.labels.split(",").map((x) => x.trim()).filter(Boolean) };
      if (f.points !== "") body.points = Number(f.points);
      if (f.due) body.due = f.due;
      if (f.sprint_id) body.sprint_id = Number(f.sprint_id);
      if (f.epic_id) body.epic_id = Number(f.epic_id);
      if (f.parent_id) body.parent_id = Number(f.parent_id);
      const r = await api<Issue>(`/api/work/projects/${pid}/issues`, { body });
      onDone(r.key);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  if (projects && !editable.length) {
    return <Modal title="Create issue" onClose={onClose}><p className="text-sm text-muted">You aren&apos;t in a project you can add issues to yet. <Link href="/work/projects?new=1" className="text-brand underline" onClick={onClose}>Create a project</Link> first.</p></Modal>;
  }
  const p = proj.data;
  return (
    <Modal title="Create issue" width="max-w-xl" onClose={onClose}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} disabled={!f.title.trim() || !pid} onClick={save}>Create</Button></>}>
      <div className="grid grid-cols-2 gap-3">
        <div>
          <Label>Project</Label>
          <select className={inputCls} value={pid ?? ""} onChange={(e) => setPid(Number(e.target.value))}>
            {editable.map((x) => <option key={x.id} value={x.id}>{x.name} ({x.key})</option>)}
          </select>
        </div>
        <div>
          <Label>Type</Label>
          <select className={inputCls} value={f.type} onChange={(e) => setF({ ...f, type: e.target.value })}>
            {TYPES.map((t) => <option key={t} value={t}>{TYPE_LABEL[t]}</option>)}
          </select>
        </div>
      </div>
      <div className="mt-3">
        <Label>Summary</Label>
        <input autoFocus className={inputCls} value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} onKeyDown={(e) => e.key === "Enter" && f.title.trim() && save()} placeholder="What needs doing?" />
      </div>
      <div className="mt-3">
        <Label>Description</Label>
        <textarea className={cn(inputCls, "h-24 py-2")} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} placeholder="Details, steps, acceptance criteria (optional)" />
      </div>
      <div className="mt-3 grid grid-cols-2 gap-3">
        <div>
          <Label>Assignee</Label>
          <PersonSelect value={f.assignee_id} onChange={(v) => setF({ ...f, assignee_id: v })} people={meta?.people ?? []} />
          {meta && f.assignee_id === null && <button className="mt-1 text-xs text-brand hover:underline" onClick={() => setF({ ...f, assignee_id: meta.me.id })}>Assign to me</button>}
        </div>
        <div>
          <Label>Priority</Label>
          <select className={inputCls} value={f.priority} onChange={(e) => setF({ ...f, priority: Number(e.target.value) })}>
            {PRIORITIES.map((x, i) => <option key={x} value={i}>{x}</option>)}
          </select>
        </div>
      </div>
      {!more ? <button onClick={() => setMore(true)} className="mt-3 text-[13px] font-medium text-brand hover:underline">More fields: sprint, epic, points, due date, labels</button> : (
        <div className="mt-3 grid grid-cols-2 gap-3">
          <div>
            <Label>Sprint</Label>
            <select className={inputCls} value={f.sprint_id} onChange={(e) => setF({ ...f, sprint_id: e.target.value })}>
              <option value="">Backlog</option>
              {p?.sprints.filter((s) => s.state !== "closed").map((s) => <option key={s.id} value={s.id}>{s.name}{s.state === "active" ? " (active)" : ""}</option>)}
            </select>
          </div>
          <div>
            <Label>Epic</Label>
            <select className={inputCls} value={f.epic_id} onChange={(e) => setF({ ...f, epic_id: e.target.value })}>
              <option value="">None</option>
              {p?.epics.map((x) => <option key={x.id} value={x.id}>{x.key} {x.title}</option>)}
            </select>
          </div>
          <div><Label>Story points</Label><input type="number" min={0} step="0.5" className={inputCls} value={f.points} onChange={(e) => setF({ ...f, points: e.target.value })} /></div>
          <div><Label>Due date</Label><input type="date" className={inputCls} value={f.due} onChange={(e) => setF({ ...f, due: e.target.value })} /></div>
          <div className="col-span-2"><Label>Labels</Label><input className={inputCls} value={f.labels} onChange={(e) => setF({ ...f, labels: e.target.value })} placeholder="comma separated, e.g. frontend, urgent" /></div>
        </div>
      )}
      {err && <p className="mt-3 text-sm text-orange-600">{err}</p>}
    </Modal>
  );
}

// ── the full issue ───────────────────────────────────────────────────────────

export function IssueDrawer({ issueKey, onClose, onChanged }: { issueKey: string; onClose: () => void; onChanged?: () => void }) {
  return (
    <Drawer title={issueKey} subtitle={<Link href={`/work/i/${issueKey}`} className="inline-flex items-center gap-1 hover:underline">Open full page <ExternalLink className="size-3" /></Link>} onClose={onClose}>
      <IssueView issueKey={issueKey} onChanged={onChanged} />
    </Drawer>
  );
}

function Inline({ value, onSave, multiline, placeholder, disabled, className }: { value: string; onSave: (v: string) => Promise<void>; multiline?: boolean; placeholder?: string; disabled?: boolean; className?: string }) {
  const [edit, setEdit] = useState(false);
  const [v, setV] = useState(value);
  const [busy, setBusy] = useState(false);
  const save = async () => { setBusy(true); try { await onSave(v); setEdit(false); } finally { setBusy(false); } };
  if (!edit) {
    return (
      <div onClick={() => !disabled && setEdit(true)} className={cn(!disabled && "cursor-text rounded-lg hover:bg-subtle", "-mx-2 px-2 py-1", className)}>
        {value ? (multiline ? <p className="whitespace-pre-wrap text-[14px] leading-relaxed">{value}</p> : value) : <span className="text-[14px] text-neutral-400">{placeholder}</span>}
      </div>
    );
  }
  return (
    <div>
      {multiline ? <textarea autoFocus className={cn(inputCls, "h-40 py-2 text-[14px]")} value={v} onChange={(e) => setV(e.target.value)} />
        : <input autoFocus className={cn(inputCls, "text-lg font-semibold")} value={v} onChange={(e) => setV(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") save(); if (e.key === "Escape") setEdit(false); }} />}
      <div className="mt-2 flex gap-2"><Button size="sm" variant="primary" busy={busy} onClick={save}>Save</Button><Button size="sm" onClick={() => { setV(value); setEdit(false); }}>Cancel</Button></div>
    </div>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[110px_1fr] items-center gap-2 py-1.5">
      <span className="text-[12px] font-medium text-muted">{label}</span>
      <div className="min-w-0 text-[13px]">{children}</div>
    </div>
  );
}

export function IssueView({ issueKey, onChanged }: { issueKey: string; onChanged?: () => void }) {
  const { meta } = useWork();
  const toast = useToast();
  const { data: it, error, reload } = useApi<IssueFull>(`/api/work/issues/${encodeURIComponent(issueKey)}`);
  const proj = useApi<ProjectFull>(it ? `/api/work/projects/${it.project_id}` : null);
  const [tab, setTab] = useState<"comments" | "history" | "time">("comments");
  const [comment, setComment] = useState("");
  const [time, setTime] = useState({ duration: "", note: "", day: "" });
  const [busy, setBusy] = useState("");
  if (error) return <p className="text-sm text-orange-600">{error}</p>;
  if (!it) return <Loading />;
  const names = Object.fromEntries((meta?.people ?? []).map((p) => [p.id, p.name]));
  const patch = async (body: Record<string, unknown>) => {
    try {
      const r = await api<{ change_ids: number[] }>(`/api/work/issues/${it.id}`, { method: "PATCH", body });
      reload();
      onChanged?.();
      return r;
    } catch (e) {
      toast((e as Error).message, true);
    }
  };
  const act = async (what: string, fn: () => Promise<unknown>) => {
    setBusy(what);
    try { await fn(); reload(); onChanged?.(); } catch (e) { toast((e as Error).message, true); } finally { setBusy(""); }
  };
  const p = proj.data;
  const ed = it.can_edit;
  return (
    <div>
      <div className="mb-2 flex flex-wrap items-center gap-1.5 text-[12px] text-muted">
        <Link href={`/work/p/${it.project.key}`} className="hover:underline">{it.project.name}</Link>
        {it.epic && <>/ <TypeIcon type="epic" /> <Link href={`/work/i/${it.epic.key}`} className="hover:underline">{it.epic.key}</Link></>}
        {it.parent && <>/ <TypeIcon type={it.parent.type} /> <Link href={`/work/i/${it.parent.key}`} className="hover:underline">{it.parent.key}</Link></>}
        / <TypeIcon type={it.type} /> <span className="font-medium text-ink">{it.key}</span>
      </div>
      <Inline key={`t-${it.title}`} value={it.title} disabled={!ed} className="text-xl font-semibold tracking-tight" onSave={async (v) => { await patch({ title: v }); }} />
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <StatusPicker status={it.status} disabled={!ed} onChange={(s) => patch({ status: s })} />
        {ed && it.type !== "subtask" && <Button size="sm" onClick={() => document.getElementById("new-sub")?.focus()}><CheckSquare className="size-3.5" /> Add subtask</Button>}
        {it.session_id && <span className="text-xs text-muted">Came from a Claude session</span>}
      </div>

      <div className="mt-5 grid gap-6 lg:grid-cols-[1fr_280px]">
        <div className="min-w-0">
          {it.signal && (
            <div className="mb-4 rounded-lg border border-line bg-subtle px-3.5 py-2.5 text-[13px]">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <span className="font-semibold">From Signal</span>
                {it.signal.kb
                  ? <Link href={`/${it.signal.kb}/signal`} className="text-brand hover:underline">{it.signal.title}</Link>
                  : <span>{it.signal.title}</span>}
                <span className="text-muted">· {it.signal.kb_name} · {it.signal.questions} question{it.signal.questions === 1 ? "" : "s"}</span>
              </div>
              <div className="mt-1 text-muted">
                {it.signal.article
                  ? <>Article: <Link href={`/${it.signal.article.kb}/servicenow/article/${it.signal.article.id}`} className="text-brand hover:underline">{it.signal.article.number ? `${it.signal.article.number} · ` : ""}{it.signal.article.title}</Link> ({it.signal.article.stage}{it.signal.article.in_chatbot ? ", in the chatbot" : ""}). </>
                  : "No article is tied to the topic yet. "}
                {it.signal.recheck?.total ? `Asked again: ${it.signal.recheck.fixed} of ${it.signal.recheck.total} answered.` : "The chatbot hasn't been asked again yet."}
              </div>
            </div>
          )}
          <h3 className="mb-1 text-[13px] font-semibold">Description</h3>
          <Inline key={`d-${it.description}`} value={it.description} multiline disabled={!ed} placeholder="Add a description…" onSave={async (v) => { await patch({ description: v }); }} />

          {(it.subtasks.length > 0 || (ed && it.type !== "subtask" && it.type !== "epic")) && (
            <div className="mt-6">
              <h3 className="mb-1.5 text-[13px] font-semibold">Subtasks {it.subtasks.length > 0 && <span className="font-normal text-muted">· {it.subtasks.filter((s) => s.category === "done").length}/{it.subtasks.length} done</span>}</h3>
              <div className="overflow-hidden rounded-lg border border-line">
                {it.subtasks.map((s) => <IssueRow key={s.id} it={s} onOpen={() => (window.location.href = `${process.env.NEXT_PUBLIC_BASE_PATH ?? ""}/work/i/${s.key}`)} />)}
                {ed && <NewChild id="new-sub" placeholder="Add a subtask and press Enter" onAdd={(title) => act("sub", () => api(`/api/work/projects/${it.project_id}/issues`, { body: { title, type: "subtask", parent_id: it.id } }))} />}
              </div>
            </div>
          )}
          {it.type === "epic" && (
            <div className="mt-6">
              <h3 className="mb-1.5 text-[13px] font-semibold">Issues in this epic <span className="font-normal text-muted">· {it.children.filter((s) => s.category === "done").length}/{it.children.length} done</span></h3>
              <div className="overflow-hidden rounded-lg border border-line">
                {it.children.map((s) => <IssueRow key={s.id} it={s} onOpen={() => (window.location.href = `${process.env.NEXT_PUBLIC_BASE_PATH ?? ""}/work/i/${s.key}`)} />)}
                {ed && <NewChild placeholder="Add a story to this epic and press Enter" onAdd={(title) => act("child", () => api(`/api/work/projects/${it.project_id}/issues`, { body: { title, type: "story", epic_id: it.id } }))} />}
              </div>
            </div>
          )}
          {(it.blocked_by.length > 0 || it.blocks.length > 0) && (
            <div className="mt-6">
              <h3 className="mb-1.5 flex items-center gap-1.5 text-[13px] font-semibold"><Link2 className="size-3.5" /> Linked issues</h3>
              {it.blocked_by.length > 0 && <p className="mb-1 text-xs font-medium text-muted">is blocked by</p>}
              <div className="overflow-hidden rounded-lg border border-line">{it.blocked_by.map((b) => <IssueRow key={b.id} it={b} onOpen={() => (window.location.href = `${process.env.NEXT_PUBLIC_BASE_PATH ?? ""}/work/i/${b.key}`)} />)}</div>
              {it.blocks.length > 0 && <p className="mb-1 mt-2 text-xs font-medium text-muted">blocks</p>}
              <div className="overflow-hidden rounded-lg border border-line">{it.blocks.map((b) => <IssueRow key={b.id} it={b} onOpen={() => (window.location.href = `${process.env.NEXT_PUBLIC_BASE_PATH ?? ""}/work/i/${b.key}`)} />)}</div>
            </div>
          )}

          <div className="mt-7 flex gap-1 border-b border-line">
            {(["comments", "history", "time"] as const).map((t) => (
              <button key={t} onClick={() => setTab(t)} className={cn("-mb-px border-b-2 px-3 py-2 text-[13px] font-medium", tab === t ? "border-brand text-ink" : "border-transparent text-muted hover:text-ink")}>
                {t === "comments" ? `Comments (${it.comments.length})` : t === "history" ? "History" : `Time (${minutes(it.time_total)})`}
              </button>
            ))}
          </div>
          {tab === "comments" && (
            <div className="mt-3">
              {ed && (
                <div className="mb-4">
                  <textarea className={cn(inputCls, "h-20 py-2")} placeholder="Add a comment…" value={comment} onChange={(e) => setComment(e.target.value)} />
                  {comment.trim() && <Button size="sm" variant="primary" className="mt-2" busy={busy === "c"} onClick={() => act("c", async () => { await api(`/api/work/issues/${it.id}/comments`, { body: { text: comment } }); setComment(""); })}>Save</Button>}
                </div>
              )}
              {[...it.comments].reverse().map((c) => (
                <div key={c.id} className="mb-4 flex gap-2.5">
                  <Avatar id={c.user_id} name={c.user} className="size-7 text-[11px]" />
                  <div className="min-w-0 flex-1">
                    <p className="text-[12px]"><b>{c.user}</b> <span className="text-muted">{ago(c.created_at)}{c.origin !== "app" ? ` · via ${ORIGIN[c.origin] ?? c.origin}` : ""}{c.edited_at ? " · edited" : ""}</span>
                      {c.mine && <button className="ml-2 text-muted hover:text-orange-600" title="Delete" onClick={() => act("dc", () => api(`/api/work/comments/${c.id}`, { method: "DELETE" }))}><Trash2 className="inline size-3" /></button>}</p>
                    <p className="mt-0.5 whitespace-pre-wrap text-[13px] leading-relaxed">{c.text}</p>
                  </div>
                </div>
              ))}
              {!it.comments.length && <p className="text-sm text-muted">No comments yet.</p>}
            </div>
          )}
          {tab === "history" && (
            <ul className="mt-3 space-y-2.5">
              {it.history.map((h) => (
                <li key={h.id} className={cn("flex items-start gap-2 text-[13px]", h.undone && "opacity-50 line-through")}>
                  <Pencil className="mt-0.5 size-3.5 shrink-0 text-muted" />
                  <span className="min-w-0 flex-1"><b>{h.actor}</b> {describe(h, names)} <span className="text-muted">· {ago(h.created_at)}</span></span>
                  {h.can_undo && <button className="flex shrink-0 items-center gap-1 text-xs text-muted hover:text-ink" onClick={() => act("u", () => api("/api/orbit/undo", { body: { change_ids: [h.id] } }))}><Undo2 className="size-3" /> Undo</button>}
                </li>
              ))}
            </ul>
          )}
          {tab === "time" && (
            <div className="mt-3">
              {ed && (
                <div className="mb-4 flex flex-wrap items-end gap-2">
                  <div><Label>Time spent</Label><input className={cn(inputCls, "w-28")} placeholder="1h 30m" value={time.duration} onChange={(e) => setTime({ ...time, duration: e.target.value })} /></div>
                  <div><Label>Day</Label><input type="date" className={cn(inputCls, "w-40")} value={time.day} onChange={(e) => setTime({ ...time, day: e.target.value })} /></div>
                  <div className="min-w-40 flex-1"><Label>What you did</Label><input className={inputCls} value={time.note} onChange={(e) => setTime({ ...time, note: e.target.value })} /></div>
                  <Button variant="primary" busy={busy === "t"} disabled={!time.duration.trim()} onClick={() => act("t", async () => {
                    await api(`/api/work/issues/${it.id}/time`, { body: { duration: time.duration, note: time.note, day: time.day || undefined } }); setTime({ duration: "", note: "", day: "" });
                  })}><Clock className="size-3.5" /> Log time</Button>
                </div>
              )}
              {it.time.map((t) => (
                <div key={t.id} className="flex items-center gap-2 border-b border-line py-2 text-[13px]">
                  <b className="w-16 tabular-nums">{minutes(t.minutes)}</b><span className="w-20 text-muted">{day(t.day)}</span><span className="w-24 truncate">{t.user}</span><span className="flex-1 truncate text-muted">{t.note}</span>
                  {t.mine && <button className="text-muted hover:text-orange-600" onClick={() => act("dt", () => api(`/api/work/time/${t.id}`, { method: "DELETE" }))}><Trash2 className="size-3.5" /></button>}
                </div>
              ))}
              {!it.time.length && <p className="text-sm text-muted">No time logged.</p>}
            </div>
          )}
        </div>

        <aside className="h-fit rounded-xl border border-line p-3.5">
          <Field label="Assignee">
            {ed ? <PersonSelect className="h-8" value={it.assignee_id} onChange={(v) => patch({ assignee_id: v })} people={meta?.people ?? []} /> : <span className="flex items-center gap-2"><Person id={it.assignee_id} name={it.assignee} /> {it.assignee ?? "Unassigned"}</span>}
            {ed && meta && it.assignee_id !== meta.me.id && <button className="mt-0.5 text-xs text-brand hover:underline" onClick={() => patch({ assignee_id: meta.me.id })}>Assign to me</button>}
          </Field>
          <Field label="Reporter">{it.reporter ?? "—"}</Field>
          <Field label="Type">
            <select disabled={!ed} className={cn(inputCls, "h-8")} value={it.type} onChange={(e) => patch({ type: e.target.value })}>{TYPES.map((t) => <option key={t} value={t}>{TYPE_LABEL[t]}</option>)}</select>
          </Field>
          <Field label="Priority">
            <select disabled={!ed} className={cn(inputCls, "h-8")} value={it.priority} onChange={(e) => patch({ priority: Number(e.target.value) })}>{PRIORITIES.map((x, i) => <option key={x} value={i}>{x}</option>)}</select>
          </Field>
          {it.project.board === "scrum" && (
            <Field label="Sprint">
              <select disabled={!ed} className={cn(inputCls, "h-8")} value={it.sprint_id ?? ""} onChange={(e) => patch({ sprint_id: e.target.value ? Number(e.target.value) : null })}>
                <option value="">Backlog</option>
                {(p?.sprints ?? []).filter((s) => s.state !== "closed" || s.id === it.sprint_id).map((s) => <option key={s.id} value={s.id}>{s.name}{s.state === "active" ? " (active)" : ""}</option>)}
              </select>
            </Field>
          )}
          {it.type !== "epic" && it.type !== "subtask" && (
            <Field label="Epic">
              <select disabled={!ed} className={cn(inputCls, "h-8")} value={it.epic_id ?? ""} onChange={(e) => patch({ epic_id: e.target.value ? Number(e.target.value) : null })}>
                <option value="">None</option>
                {(p?.epics ?? []).map((x) => <option key={x.id} value={x.id}>{x.key} {x.title}</option>)}
              </select>
            </Field>
          )}
          <Field label="Story points"><NumberField key={`p-${it.points}`} disabled={!ed} value={it.points} onSave={(v) => patch({ points: v })} /></Field>
          <Field label="Due date"><input type="date" disabled={!ed} className={cn(inputCls, "h-8")} value={it.due ?? ""} onChange={(e) => patch({ due: e.target.value || null })} /></Field>
          <Field label="Labels"><LabelsField key={`l-${it.labels.join()}`} disabled={!ed} value={it.labels} onSave={(v) => patch({ labels: v })} /></Field>
          <Field label="Blocked by"><BlockersField disabled={!ed} issue={it} onSave={(ids) => patch({ depends_on: ids })} /></Field>
          <div className="mt-2 border-t border-line pt-2 text-[11px] leading-relaxed text-muted">
            Created {ago(it.created_at)} by {it.created_by}<br />Updated {ago(it.updated_at)}{it.done_at && <><br />Resolved {ago(it.done_at)}</>}
          </div>
          {it.can_admin && (
            <button className="mt-3 flex items-center gap-1 text-xs text-muted hover:text-orange-600" onClick={async () => {
              if (!confirm(`Delete ${it.key}? This can't be undone.`)) return;
              try { await api(`/api/work/issues/${it.id}`, { method: "DELETE" }); onChanged?.(); window.location.href = `${process.env.NEXT_PUBLIC_BASE_PATH ?? ""}/work/p/${it.project.key}`; } catch (e) { toast((e as Error).message, true); }
            }}><Trash2 className="size-3" /> Delete issue</button>
          )}
        </aside>
      </div>
    </div>
  );
}

function NewChild({ id, placeholder, onAdd }: { id?: string; placeholder: string; onAdd: (title: string) => Promise<void> }) {
  const [v, setV] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <div className="flex items-center gap-2 bg-white px-3 py-1.5">
      {busy ? <Loader2 className="size-4 animate-spin text-muted" /> : <span className="size-4" />}
      <input id={id} className="h-7 flex-1 bg-transparent text-[13px] outline-none placeholder:text-neutral-400" placeholder={placeholder} value={v} onChange={(e) => setV(e.target.value)}
        onKeyDown={async (e) => { if (e.key === "Enter" && v.trim()) { setBusy(true); try { await onAdd(v.trim()); setV(""); } finally { setBusy(false); } } }} />
    </div>
  );
}

function NumberField({ value, onSave, disabled }: { value: number | null; onSave: (v: number | null) => void; disabled?: boolean }) {
  const [v, setV] = useState(value == null ? "" : String(value));
  return <input type="number" min={0} step="0.5" disabled={disabled} className={cn(inputCls, "h-8")} value={v} onChange={(e) => setV(e.target.value)}
    onBlur={() => { const n = v === "" ? null : Number(v); if (n !== value) onSave(n); }} />;
}

function LabelsField({ value, onSave, disabled }: { value: string[]; onSave: (v: string[]) => void; disabled?: boolean }) {
  const [v, setV] = useState(value.join(", "));
  return <input disabled={disabled} className={cn(inputCls, "h-8")} value={v} placeholder="None" onChange={(e) => setV(e.target.value)}
    onBlur={() => { const n = v.split(",").map((x) => x.trim().toLowerCase()).filter(Boolean); if (n.join(",") !== value.join(",")) onSave(n); }} />;
}

function BlockersField({ issue, onSave, disabled }: { issue: IssueFull; onSave: (ids: number[]) => void; disabled?: boolean }) {
  const [adding, setAdding] = useState("");
  const toast = useToast();
  return (
    <div>
      <div className="flex flex-wrap gap-1">
        {issue.blocked_by.map((b) => (
          <span key={b.id} className={cn("inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[12px]", b.category === "done" ? "bg-emerald-50 text-emerald-700 line-through" : "bg-orange-50 text-orange-700")}>
            <AlertCircle className="size-3" />{b.key}
            {!disabled && <button className="ml-0.5 opacity-60 hover:opacity-100" onClick={() => onSave(issue.depends_on.filter((x) => x !== b.id))}>×</button>}
          </span>
        ))}
        {!issue.blocked_by.length && <span className="text-muted">None</span>}
      </div>
      {!disabled && (
        <input className={cn(inputCls, "mt-1 h-7 text-[12px]")} placeholder="Add a key, e.g. KBC-3" value={adding} onChange={(e) => setAdding(e.target.value)}
          onKeyDown={async (e) => {
            if (e.key !== "Enter" || !adding.trim()) return;
            try { const b = await api<Issue>(`/api/work/issues/${encodeURIComponent(adding.trim())}`); onSave([...issue.depends_on, b.id]); setAdding(""); } catch (err) { toast((err as Error).message, true); }
          }} />
      )}
    </div>
  );
}

/** The comment bubble count, for rows that want it. */
export const CommentCount = ({ n }: { n: number }) => (n ? <span className="flex items-center gap-0.5 text-[11px] text-muted"><MessageSquare className="size-3" />{n}</span> : null);
