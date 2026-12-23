"use client";
import { ArrowUpRight, Inbox, KeyRound, Pencil, Plus, ShieldCheck, UserPlus } from "lucide-react";
import { useMemo, useState } from "react";
import { api, useApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import { PRIORITIES, STATUS_DOT, STATUS_LABEL, selectCls, type Issue, type StatusId } from "@/lib/work";
import { Avatar, Button, Loading, Modal, inputCls, useToast } from "@/components/ui";
import { IssueDrawer, IssueRow, PersonSelect } from "@/components/work/bits";
import { useWork } from "@/components/work/shell";

/* The team: who does what and who reports to whom, with what each person has open. Under the chart: what waits for
   your review (work In review goes to the person's manager), what your reports are on, and, for whoever hands work out
   (the director, the scrum lead, an admin), the intake of work nobody owns yet. */

type OrgRole = "director" | "scrum" | "lead" | "member";
type Person = { id: number; name: string; title: string; org_role: OrgRole; manager_id: number | null; also_reports_to: number[]; has_login: boolean;
  counts: Partial<Record<StatusId, number>>; doing: Issue[] };
type Team = { people: Person[]; me: number; can_arrange: boolean; others: { id: number; name: string }[]; reports: number[]; review: Issue[]; intake: Issue[];
  projects: { id: number; key: string; name: string }[]; roles: OrgRole[] };

const ROLE: Record<OrgRole, { label: string; does: string; tone: string }> = {
  director: { label: "Director", does: "Makes the calls. Sees and manages every project.", tone: "bg-neutral-900 text-white" },
  scrum: { label: "Scrum lead", does: "Hands work out, runs sprints and tickets. Sees and manages every project.", tone: "bg-violet-100 text-violet-800" },
  lead: { label: "Lead", does: "Has people reporting to them: their reports' work comes here for review.", tone: "bg-blue-100 text-blue-800" },
  member: { label: "Member", does: "Does the work.", tone: "bg-neutral-100 text-neutral-700" },
};
const SHOWN: StatusId[] = ["doing", "review", "blocked", "todo"];

export default function TeamPage() {
  const { refreshKey } = useWork();
  const toast = useToast();
  const [n, setN] = useState(0);
  const d = useApi<Team>(`/api/work/team?r=${refreshKey}-${n}`);
  const [open, setOpen] = useState<string | null>(null);
  const [edit, setEdit] = useState<Person | "new" | null>(null);
  const [asking, setAsking] = useState(false);
  const t = d.data;
  const again = () => setN((x) => x + 1);
  const by = useMemo(() => new Map((t?.people ?? []).map((p) => [p.id, p])), [t]);
  // the chart, top down: whoever has no manager on the team first, then each one's reports under them
  const levels = useMemo(() => {
    const out: Person[][] = [];
    let row = (t?.people ?? []).filter((p) => !p.manager_id || !by.has(p.manager_id));
    const seen = new Set<number>();
    while (row.length) {
      out.push(row);
      row.forEach((p) => seen.add(p.id));
      const ids = new Set(row.map((p) => p.id));
      const order = row.map((p) => p.id);                         // each one's reports sit together, under them
      row = (t?.people ?? []).filter((p) => p.manager_id != null && ids.has(p.manager_id) && !seen.has(p.id))
        .sort((x, y) => order.indexOf(x.manager_id!) - order.indexOf(y.manager_id!) || x.name.localeCompare(y.name));
    }
    return out;
  }, [t, by]);
  const assign = async (it: Issue, who: number | null) => {
    try { await api(`/api/work/issues/${it.id}`, { method: "PATCH", body: { assignee_id: who } }); again(); } catch (e) { toast((e as Error).message, true); }
  };
  if (!t) return d.error ? <p className="p-8 text-sm text-muted">{d.error}</p> : <Loading />;
  const reports = t.people.filter((p) => t.reports.includes(p.id));
  return (
    <div className="mx-auto max-w-6xl px-7 py-6">
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1">
          <h1 className="text-xl font-semibold tracking-tight">Team</h1>
          <p className="mt-0.5 text-[13px] text-muted">Who does what and who reports to whom. Work moved to In Review goes to the person&apos;s manager; work nobody owns waits in the intake.</p>
        </div>
        {!!t.projects.length && <Button onClick={() => setAsking(true)}><Inbox className="size-4" /> New request</Button>}
        {t.can_arrange && <Button variant="primary" onClick={() => setEdit("new")}><UserPlus className="size-4" /> Add person</Button>}
      </div>

      {!t.people.length ? (
        <div className="mt-6 rounded-2xl border border-dashed border-neutral-300 px-6 py-12 text-center text-sm text-muted">
          Nobody is on the team yet.{t.can_arrange ? " Add the people you work with, then set who reports to whom." : " An admin sets it up."}
        </div>
      ) : (
        <section className="mt-6 space-y-3 overflow-x-auto rounded-2xl border border-line bg-subtle p-5">
          {levels.map((row, i) => (
            <div key={i} className="flex flex-wrap justify-center gap-3">
              {row.map((p) => {
                const boss = p.manager_id ? by.get(p.manager_id) : null, also = p.also_reports_to.map((x) => by.get(x)?.name).filter(Boolean);
                const total = SHOWN.reduce((s, k) => s + (p.counts[k] ?? 0), 0);
                return (
                  <div key={p.id} className={cn("group relative w-[250px] rounded-xl border bg-white p-3.5 shadow-[0_1px_2px_rgba(0,0,0,0.04)]", p.id === t.me ? "border-ink ring-1 ring-ink/70" : "border-line")}>
                    <div className="flex items-center gap-2.5">
                      <Avatar id={p.id} name={p.name} className="size-9 text-[12px]" />
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-[14px] font-semibold">{p.name}{p.id === t.me && <span className="font-normal text-muted"> (you)</span>}</p>
                        <p className="truncate text-[12px] text-muted">{p.title || ROLE[p.org_role].label}</p>
                      </div>
                      {t.can_arrange && <button onClick={() => setEdit(p)} aria-label={`Edit ${p.name}`} className="rounded-md p-1 text-neutral-400 opacity-0 hover:bg-neutral-100 hover:text-ink focus:opacity-100 group-hover:opacity-100"><Pencil className="size-3.5" /></button>}
                    </div>
                    <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
                      <span className={cn("rounded-full px-2 py-0.5 text-[10.5px] font-medium", ROLE[p.org_role].tone)} title={ROLE[p.org_role].does}>{ROLE[p.org_role].label}</span>
                      {!p.has_login && <span className="flex items-center gap-1 rounded-full bg-amber-50 px-2 py-0.5 text-[10.5px] font-medium text-amber-800" title="On the team and can be assigned work, but has no sign-in yet"><KeyRound className="size-3" /> No sign-in yet</span>}
                    </div>
                    {(boss || !!also.length) && <p className="mt-2 flex items-center gap-1 text-[11.5px] text-muted"><ArrowUpRight className="size-3" /> Reports to {[boss?.name, ...also].filter(Boolean).join(" and ")}</p>}
                    <div className="mt-2.5 flex items-center gap-2.5 border-t border-line pt-2.5 text-[11.5px] text-neutral-600">
                      {total ? SHOWN.filter((k) => p.counts[k]).map((k) => (
                        <span key={k} className="flex items-center gap-1" title={STATUS_LABEL[k]}><span className="size-2 rounded-full" style={{ background: STATUS_DOT[k] }} />{p.counts[k]}</span>
                      )) : <span className="text-muted">Nothing open you can see</span>}
                    </div>
                    {p.doing.slice(0, 2).map((it) => (
                      <button key={it.id} onClick={() => setOpen(it.key)} className="mt-1.5 flex w-full items-center gap-1.5 rounded-md px-1 py-0.5 text-left text-[12px] hover:bg-neutral-100">
                        <span className="size-1.5 shrink-0 rounded-full" style={{ background: STATUS_DOT[it.status] }} /><span className="shrink-0 font-medium text-neutral-500">{it.key}</span><span className="truncate">{it.title}</span>
                      </button>
                    ))}
                  </div>
                );
              })}
            </div>
          ))}
        </section>
      )}

      <div className="mt-7 grid gap-7 lg:grid-cols-2">
        <section>
          <h2 className="mb-1.5 flex items-center gap-1.5 text-[13px] font-semibold"><ShieldCheck className="size-4" /> Waiting for your review <span className="font-normal text-muted">{t.review.length}</span></h2>
          {t.review.length ? <div className="overflow-hidden rounded-xl border border-line">{t.review.map((i) => <IssueRow key={i.id} it={i} onOpen={() => setOpen(i.key)} />)}</div>
            : <p className="rounded-xl border border-dashed border-neutral-300 px-4 py-6 text-center text-[13px] text-muted">Nothing is waiting for you to check.</p>}
          {!!reports.length && (<>
            <h2 className="mb-1.5 mt-6 text-[13px] font-semibold">Your reports <span className="font-normal text-muted">{reports.length}</span></h2>
            <div className="space-y-3">
              {reports.map((p) => (
                <div key={p.id} className="overflow-hidden rounded-xl border border-line">
                  <p className="flex items-center gap-2 border-b border-line bg-subtle px-3 py-1.5 text-[12.5px] font-medium"><Avatar id={p.id} name={p.name} className="size-5 text-[9px]" />{p.name}<span className="font-normal text-muted">{p.title}</span></p>
                  {p.doing.length ? p.doing.map((i) => <IssueRow key={i.id} it={i} onOpen={() => setOpen(i.key)} />) : <p className="px-3 py-3 text-[12.5px] text-muted">Nothing in progress, in review or blocked.</p>}
                </div>
              ))}
            </div>
          </>)}
        </section>
        {t.can_arrange && (
          <section>
            <h2 className="mb-1.5 flex items-center gap-1.5 text-[13px] font-semibold"><Inbox className="size-4" /> Intake: nobody owns these yet <span className="font-normal text-muted">{t.intake.length}</span></h2>
            {t.intake.length ? (
              <div className="overflow-hidden rounded-xl border border-line">
                {t.intake.map((i) => (
                  <IssueRow key={i.id} it={i} onOpen={() => setOpen(i.key)}
                    right={<span onClick={(e) => e.stopPropagation()}><PersonSelect value={null} onChange={(v) => assign(i, v)} people={t.people} className="h-7 w-32 text-[12px]" /></span>} />
                ))}
              </div>
            ) : <p className="rounded-xl border border-dashed border-neutral-300 px-4 py-6 text-center text-[13px] text-muted">Everything open has an owner.</p>}
          </section>
        )}
      </div>

      {open && <IssueDrawer issueKey={open} onClose={() => setOpen(null)} onChanged={again} />}
      {edit && <EditPerson p={edit === "new" ? null : edit} t={t} onClose={() => setEdit(null)} onDone={() => { setEdit(null); again(); }} />}
      {asking && <NewRequest t={t} onClose={() => setAsking(false)} onDone={(key) => { setAsking(false); again(); toast(`${key} is in the intake`); }} />}
    </div>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return <label className="block"><span className="mb-1 block text-[12.5px] font-medium">{label}</span>{children}</label>;
}

/** Add someone to the team (a new name, or an account that isn't on it yet), or change a person's title, role and lines. */
function EditPerson({ p, t, onClose, onDone }: { p: Person | null; t: Team; onClose: () => void; onDone: () => void }) {
  const toast = useToast();
  const [existing, setExisting] = useState<number | null>(null);
  const [name, setName] = useState("");
  const [title, setTitle] = useState(p?.title ?? "");
  const [role, setRole] = useState<OrgRole>(p?.org_role ?? "member");
  const [manager, setManager] = useState<number | null>(p?.manager_id ?? null);
  const [also, setAlso] = useState<number | null>(p?.also_reports_to[0] ?? null);
  const [busy, setBusy] = useState(false);
  const id = p?.id ?? existing;
  const others = t.people.filter((x) => x.id !== id);
  const save = async (off = false) => {
    setBusy(true);
    try {
      const body = { title, org_role: off ? "" : role, manager_id: manager, no_manager: manager === null, also_reports_to: also ? [also] : [] };
      if (id) await api(`/api/work/team/${id}`, { method: "PUT", body });
      else await api("/api/work/team/people", { method: "POST", body: { ...body, name } });
      onDone();
    } catch (e) { toast((e as Error).message, true); } finally { setBusy(false); }
  };
  return (
    <Modal title={p ? p.name : "Add a person"} onClose={onClose}
      footer={<>
        {p && <Button variant="ghost" className="mr-auto" disabled={busy} onClick={() => save(true)}>Take off the team</Button>}
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="primary" busy={busy} disabled={!p && !existing && !name.trim()} onClick={() => save()}>{p ? "Save" : "Add"}</Button>
      </>}>
      <div className="space-y-3.5">
        {!p && (<>
          {!!t.others.length && (
            <Field label="Someone who already has an account">
              <select className={cn(selectCls, "w-full")} value={existing ?? ""} onChange={(e) => setExisting(Number(e.target.value) || null)}>
                <option value="">A new person</option>
                {t.others.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
              </select>
            </Field>
          )}
          {!existing && <Field label="Name"><input autoFocus className={inputCls} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Hedi" /></Field>}
          {!existing && <p className="-mt-1.5 text-[12px] text-muted">They can be assigned work and appear on the chart straight away. They can&apos;t sign in until an admin gives them a password in Settings.</p>}
        </>)}
        <Field label="What they do"><input className={inputCls} value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Developer, GA Data, Director" /></Field>
        <Field label="Part in the team">
          <select className={cn(selectCls, "w-full")} value={role} onChange={(e) => setRole(e.target.value as OrgRole)}>
            {t.roles.map((r) => <option key={r} value={r}>{ROLE[r].label}</option>)}
          </select>
          <span className="mt-1 block text-[12px] text-muted">{ROLE[role].does}</span>
        </Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Reports to"><PersonSelect value={manager} onChange={setManager} people={others} className="w-full" /></Field>
          <Field label="And also to"><PersonSelect value={also} onChange={setAlso} people={others.filter((x) => x.id !== manager)} className="w-full" /></Field>
        </div>
      </div>
    </Modal>
  );
}

/** Something that was asked for and has no owner yet: it goes to the intake for whoever hands the work out. */
function NewRequest({ t, onClose, onDone }: { t: Team; onClose: () => void; onDone: (key: string) => void }) {
  const toast = useToast();
  const [project, setProject] = useState(t.projects[0]?.id ?? 0);
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [by, setBy] = useState<number | null>(t.people.some((p) => p.id === t.me) ? t.me : null);
  const [priority, setPriority] = useState(2);
  const [busy, setBusy] = useState(false);
  const send = async () => {
    setBusy(true);
    try {
      const it = await api<Issue>("/api/work/team/requests", { method: "POST", body: { project_id: project, title, description, requested_by: by, priority } });
      onDone(it.key);
    } catch (e) { toast((e as Error).message, true); } finally { setBusy(false); }
  };
  return (
    <Modal title="New request" onClose={onClose} width="max-w-lg"
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} disabled={!title.trim() || !project} onClick={send}><Plus className="size-4" /> Send to intake</Button></>}>
      <div className="space-y-3.5">
        <Field label="What is needed"><input autoFocus className={inputCls} value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Enrollment report by program for spring" /></Field>
        <Field label="Details"><textarea className={cn(inputCls, "h-24 py-2")} value={description} onChange={(e) => setDescription(e.target.value)} placeholder="Why, by when, anything that helps whoever picks it up" /></Field>
        <div className="grid grid-cols-3 gap-3">
          <Field label="Project"><select className={cn(selectCls, "w-full")} value={project} onChange={(e) => setProject(Number(e.target.value))}>{t.projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
          <Field label="Asked for by"><PersonSelect value={by} onChange={setBy} people={t.people} className="w-full" /></Field>
          <Field label="Priority"><select className={cn(selectCls, "w-full")} value={priority} onChange={(e) => setPriority(Number(e.target.value))}>{PRIORITIES.map((p, i) => <option key={p} value={i}>{p}</option>)}</select></Field>
        </div>
      </div>
    </Modal>
  );
}
