"use client";
import { ChevronRight, MessageSquare, Pencil, Plus, RotateCcw, Search, Send, UserMinus } from "lucide-react";
import { Fragment, useState, type FormEvent, type ReactNode } from "react";
import { Shell } from "@/components/shell";
import { Button, Card, Confirm, ErrorBox, Field, inputCls, Modal, Pill, useToast } from "@/components/ui";
import { api, BASE, useApi } from "@/lib/api";
import { compareToNormal, hours, PER_DAY, stretches, times, type Mark } from "@/lib/slots";
import { cn, initials, showPhone, weekLabel } from "@/lib/utils";

type Student = { id: number; name: string; email: string; phone: string | null; status: "invited" | "signed_up";
  normal: string; // their normal week, 90 half hours ("1" = free); all busy until they set it
  // weeks that differ from their normal one, from this week on; slots already filled in (a posted week: as frozen at publish)
  changes: { week: string; note: string | null; slots: string; posted: boolean }[];
  hours_next_week: number | null; // null until next week's schedule is opened
  removed_on: string | null }; // first day they're gone (Texas date); null = active
type Filter = "all" | Student["status"];
type Form = { id?: number; name: string; email: string; phone: string };

const FILTERS: { key: Filter; label: string }[] = [
  { key: "all", label: "All" },
  { key: "signed_up", label: "Signed up" },
  { key: "invited", label: "Invited" },
];

/** Today in Texas as "2026-12-18", the same calendar the server uses for removal dates. */
const texasToday = () => new Date().toLocaleDateString("en-CA", { timeZone: "America/Chicago" });
/** "2026-12-18" plus n days, still as "YYYY-MM-DD". In UTC so no time zone can shift the day. */
const addDays = (day: string, n: number) => new Date(Date.parse(`${day}T00:00:00Z`) + n * 864e5).toISOString().slice(0, 10);
/** "2026-12-18" → "Dec 18". */
const dayLabel = (day: string) =>
  new Date(`${day}T00:00:00Z`).toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });

// the API texts the same words (students.text_invite): keep them in step
const inviteText = (s: Student) =>
  `Hi ${s.name.split(/\s+/)[0]}, you've been added to TTU SA Staffing. Sign up with ${s.email} to set the hours you're free: ${window.location.origin}${BASE}/signup`;

export default function StudentsPage() {
  return (
    <Shell role="manager">
      <Students />
    </Shell>
  );
}

function Students() {
  const toast = useToast();
  const { data: students, error, reload } = useApi<Student[]>("/api/students", true);
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [form, setForm] = useState<Form | null>(null);
  const [copyBox, setCopyBox] = useState<string | null>(null); // shown when the browser blocks the clipboard
  const [removing, setRemoving] = useState<Student | null>(null);
  const [texting, setTexting] = useState<Student | null>(null); // whose "Send text" confirm is open
  const [open, setOpen] = useState<number | null>(null); // the student whose free hours are shown under their row

  const today = texasToday();
  const gone = (students ?? []).filter((s) => s.removed_on && s.removed_on <= today);
  const all = (students ?? []).filter((s) => !gone.includes(s)); // still here, including those leaving later
  const needle = q.trim().toLowerCase();
  const shown = all.filter((s) => (filter === "all" || s.status === filter)
    && (s.name.toLowerCase().includes(needle) || s.email.includes(needle)));
  const signedUp = all.filter((s) => s.status === "signed_up").length;

  const restore = async (s: Student) => {
    try {
      await api(`/api/students/${s.id}/restore`, { method: "POST" });
      reload();
      toast(`${s.name} restored`);
    } catch (e) {
      toast((e as Error).message);
    }
  };

  const copyInvite = async (s: Student) => {
    const text = inviteText(s);
    try {
      await navigator.clipboard.writeText(text);
      toast("Invite copied");
    } catch {
      setCopyBox(text);
    }
  };

  const textInvite = async (s: Student) => {
    try {
      await api(`/api/students/${s.id}/text-invite`, { method: "POST" });
      toast(`Invite texted to ${s.name}`);
    } catch (e) {
      toast((e as Error).message);
    }
  };

  return (
    <>
      <div className="mb-5 flex flex-wrap items-center gap-3">
        <div className="mr-auto">
          <h1 className="text-xl font-bold">Students</h1>
          {students && <p className="text-sm text-muted">{signedUp} signed up · {all.length - signedUp} invited</p>}
        </div>
        <label className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-neutral-400" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search name or email" aria-label="Search students"
            className="h-9 w-56 rounded-lg border border-neutral-300 bg-white pl-8 pr-3 text-sm outline-none focus:border-brand focus:ring-2 focus:ring-brand/20" />
        </label>
        <div className="flex rounded-lg bg-neutral-200 p-0.5" role="group" aria-label="Filter by account">
          {FILTERS.map((f) => (
            <button key={f.key} onClick={() => setFilter(f.key)} aria-pressed={filter === f.key}
              className={cn("rounded-md px-3 py-1 text-xs font-bold", filter === f.key ? "bg-white text-ink shadow-sm" : "text-neutral-600")}>
              {f.label}
            </button>
          ))}
        </div>
        <Button variant="primary" onClick={() => setForm({ name: "", email: "", phone: "" })}><Plus className="size-4" />Add student</Button>
      </div>

      {error && <ErrorBox>{error}</ErrorBox>}

      {students && (
        <Card className="overflow-x-auto">
          <table className="w-full min-w-[760px] text-sm">
            <thead>
              <tr className="border-b-2 border-black text-left text-xs text-muted">
                <th className="px-4 py-2.5 font-semibold">Name</th>
                <th className="px-4 py-2.5 font-semibold">Phone</th>
                <th className="px-4 py-2.5 font-semibold">Account</th>
                <th className="px-4 py-2.5 font-semibold">Different weeks</th>
                <th className="px-4 py-2.5 text-right font-semibold">Hours next week</th>
                <th className="px-4 py-2.5"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {shown.map((s) => {
                const canOpen = s.status === "signed_up"; // invited students have no free hours yet
                const isOpen = canOpen && open === s.id;
                const toggle = () => setOpen(isOpen ? null : s.id);
                return (
                <Fragment key={s.id}>
                <tr onClick={canOpen ? toggle : undefined}
                  className={cn("border-b border-line last:border-0", canOpen && "cursor-pointer hover:bg-[#fafafa]", isOpen && "border-transparent bg-[#fff5f5] hover:bg-[#fff5f5]")}>
                  <td className="px-4 py-3">
                    <div className="flex items-center gap-3">
                      {canOpen
                        ? <button onClick={(e) => { e.stopPropagation(); toggle(); }} aria-expanded={isOpen} aria-label={`When ${s.name} is free`}
                            className="-ml-1.5 flex-none rounded p-0.5 text-neutral-400 hover:text-brand">
                            <ChevronRight className={cn("size-4 transition-transform", isOpen && "rotate-90 text-brand")} />
                          </button>
                        : <span className="w-[22px] flex-none" />}
                      <span className={cn("flex size-8 shrink-0 items-center justify-center rounded-full text-[11px] font-bold text-white",
                        s.status === "signed_up" ? "bg-brand" : "bg-neutral-700")}>{initials(s.name)}</span>
                      <div className="min-w-0">
                        <div className="font-semibold">{s.name}</div>
                        <div className="truncate text-xs text-muted">{s.email}</div>
                        {s.removed_on && <div className="text-xs font-semibold text-muted">Leaving after {dayLabel(addDays(s.removed_on, -1))}</div>}
                      </div>
                    </div>
                  </td>
                  <td className="px-4 py-3">{s.phone ? showPhone(s.phone) : <span className="text-xs text-muted">Not given yet</span>}</td>
                  <td className="px-4 py-3">{s.status === "signed_up" ? <Pill tone="ok">Signed up</Pill> : <Pill tone="wait">Invited</Pill>}</td>
                  <td className="px-4 py-3">
                    {s.changes.map((c) => (
                      <div key={c.week} className="max-w-60 break-words font-semibold text-brand">{weekLabel(c.week)}{c.note && `: ${c.note}`}</div>
                    ))}
                    {s.changes.length === 0 && s.status === "signed_up" && <span className="text-muted">Normal</span>}
                  </td>
                  <td className="px-4 py-3 text-right tabular-nums">{s.hours_next_week ?? ""}</td>
                  <td className="px-4 py-3">
                    {/* the row opens on click: its buttons must not */}
                    <div className="flex justify-end gap-2" onClick={(e) => e.stopPropagation()}>
                      {s.status === "invited" && <Button variant="ghost" className="h-8 px-2.5 text-xs" onClick={() => copyInvite(s)}><Send className="size-3.5" />Copy invite</Button>}
                      {s.status === "invited" && !s.removed_on && (
                        // the tooltip sits on a wrapper: a disabled button gets no hover in some browsers
                        <span title={s.phone ? undefined : "Add a student number to send SMS"}>
                          <Button variant="ghost" className="h-8 px-2.5 text-xs" disabled={!s.phone} onClick={() => setTexting(s)}>
                            <MessageSquare className="size-3.5" />Send text
                          </Button>
                        </span>
                      )}
                      <Button className="h-8 px-2.5 text-xs" onClick={() => setForm({ id: s.id, name: s.name, email: s.email, phone: s.phone ?? "" })}>
                        <Pencil className="size-3.5" />Edit
                      </Button>
                      {s.removed_on
                        ? <Button className="h-8 px-2.5 text-xs" onClick={() => restore(s)}><RotateCcw className="size-3.5" />Restore</Button>
                        : <Button className="h-8 px-2.5 text-xs" onClick={() => setRemoving(s)}><UserMinus className="size-3.5" />Remove</Button>}
                    </div>
                  </td>
                </tr>
                {isOpen && (
                  <tr className="border-b border-line bg-[#fff5f5]">
                    <td colSpan={6} className="px-4 pb-5 pt-1 sm:pl-14"><FreeStrips s={s} /></td>
                  </tr>
                )}
                </Fragment>
                );
              })}
              {shown.length === 0 && (
                <tr><td colSpan={6} className="px-4 py-10 text-center text-sm text-muted">
                  {!students.length ? "No students yet. Add one to send them an invite." : "No students match."}
                </td></tr>
              )}
            </tbody>
          </table>
        </Card>
      )}

      {gone.length > 0 && (
        <details className="mt-5">
          <summary className="cursor-pointer text-sm font-bold">Removed ({gone.length})</summary>
          <Card className="mt-2">
            {gone.map((s) => (
              <div key={s.id} className="flex items-center gap-3 border-b border-line px-4 py-3 text-sm last:border-0">
                <div className="mr-auto min-w-0">
                  <div className="font-semibold">{s.name}</div>
                  <div className="truncate text-xs text-muted">{s.email} · last day {dayLabel(addDays(s.removed_on!, -1))}</div>
                </div>
                <Button className="h-8 px-2.5 text-xs" onClick={() => restore(s)}><RotateCcw className="size-3.5" />Restore</Button>
              </div>
            ))}
          </Card>
        </details>
      )}

      {removing && <RemoveBox s={removing} today={today} onClose={() => setRemoving(null)}
        onDone={(msg) => { setRemoving(null); reload(); toast(msg); }} />}

      {texting && (
        <Confirm title={`Text ${texting.name}?`} ok="Send text" onOk={() => textInvite(texting)} onClose={() => setTexting(null)}>
          <p className="mb-2">You will send this text to {texting.name} at {showPhone(texting.phone ?? "")}:</p>
          <p className="rounded-lg bg-subtle p-3 text-ink">{inviteText(texting)}</p>
        </Confirm>
      )}

      {form && <StudentForm form={form} onClose={() => setForm(null)} onSaved={(msg) => { setForm(null); reload(); toast(msg); }} />}

      {copyBox && (
        <Modal title="Copy this invite" onClose={() => setCopyBox(null)}>
          <p className="mb-2 text-sm text-muted">Your browser blocked copying. Select the text and copy it yourself.</p>
          <textarea readOnly value={copyBox} rows={4} onFocus={(e) => e.target.select()} autoFocus
            className="w-full rounded-lg border border-neutral-300 p-2.5 text-sm" />
        </Modal>
      )}
    </>
  );
}

/** Add (no id) or edit (with id) a student. API errors, like a taken email, show inside the form. */
function StudentForm({ form, onClose, onSaved }: { form: Form; onClose: () => void; onSaved: (msg: string) => void }) {
  const [f, setF] = useState(form);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const editing = form.id !== undefined;
  const set = (k: keyof Form) => (e: { target: { value: string } }) => { setF({ ...f, [k]: e.target.value }); setErr(null); };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      if (editing) {
        // only what was changed here: the list may be old, and the student may have added their phone since
        const body = Object.fromEntries(Object.entries(f).filter(([k, v]) => v !== form[k as keyof Form]));
        await api(`/api/students/${form.id}`, { method: "PATCH", body });
      } else await api("/api/students", { body: f });
      onSaved(editing ? "Saved" : `${f.name.trim()} added as Invited`);
    } catch (e) {
      setErr((e as Error).message);
      setBusy(false);
    }
  };

  return (
    <Modal title={editing ? "Edit student" : "Add a student"} onClose={onClose}>
      <form onSubmit={submit} className="space-y-3.5" noValidate>
        <Field label="Full name" autoFocus value={f.name} onChange={set("name")} />
        <Field label="TTU email" type="email" value={f.email} onChange={set("email")} />
        <Field label="Mobile phone (optional)" type="tel" inputMode="tel" placeholder="806 555 0101"
          hint="Leave blank if you don't know it. They'll add it when they sign up." value={f.phone} onChange={set("phone")} />
        {!editing && <p className="text-xs text-muted">They&apos;ll show as <b>Invited</b> until they create their account. Use &quot;Copy invite&quot; to send them the sign-up link.</p>}
        {err && <ErrorBox>{err}</ErrorBox>}
        <div className="flex justify-end gap-2 pt-1">
          <Button type="button" onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" busy={busy} disabled={!f.name.trim() || !f.email.trim()}>{editing ? "Save" : "Add"}</Button>
        </div>
      </form>
    </Modal>
  );
}

/** Remove now, or after a last day. Shows how many of their shifts it frees before Ceasar confirms. */
function RemoveBox({ s, today, onClose, onDone }: { s: Student; today: string; onClose: () => void; onDone: (msg: string) => void }) {
  const [later, setLater] = useState(false);
  const [lastDay, setLastDay] = useState(today);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const day = later ? lastDay : null; // null = remove now
  // the same choice the Remove button sends, so the count matches what happens; refetched when the choice changes
  const frees = useApi<{ shifts: number }>(later && !lastDay ? null : `/api/students/${s.id}/frees${day ? `?last_day=${day}` : ""}`);
  const from = day ? addDays(day, 1) : today;
  const n = frees.data?.shifts;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      await api(`/api/students/${s.id}/remove`, { body: { last_day: day } });
      onDone(day ? `${s.name} leaves after ${dayLabel(day)}` : `${s.name} removed`);
    } catch (e) {
      setErr((e as Error).message);
      setBusy(false);
    }
  };

  return (
    <Modal title={`Remove ${s.name}?`} onClose={onClose}>
      <form onSubmit={submit} className="space-y-3 text-sm">
        <label className="flex items-center gap-2">
          <input type="radio" name="when" checked={!later} onChange={() => { setLater(false); setErr(null); }} className="accent-brand" />
          Remove now
        </label>
        <label className="flex items-center gap-2">
          <input type="radio" name="when" checked={later} onChange={() => { setLater(true); setErr(null); }} className="accent-brand" />
          Remove after their last day
        </label>
        {later && (
          <input type="date" min={today} value={lastDay} onChange={(e) => { setLastDay(e.target.value); setErr(null); }}
            aria-label="Last day" className={cn(inputCls, "ml-6 w-auto")} />
        )}
        <p className="text-muted">
          {n === undefined ? "\u00a0" : n === 0 ? "No shifts to free." : `This frees ${n} shift${n === 1 ? "" : "s"} from ${dayLabel(from)} on.`}
        </p>
        <p className="text-xs text-muted">They can&apos;t sign in from then on. Their past shifts stay in old schedules, and you can Restore them.</p>
        {(err || frees.error) && <ErrorBox>{err || frees.error}</ErrorBox>}
        <div className="flex justify-end gap-2 pt-1">
          <Button type="button" autoFocus onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" busy={busy} disabled={later && !lastDay}>Remove</Button>
        </div>
      </form>
    </Modal>
  );
}

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri"];
const MARKS: { mark: Exclude<Mark, null>; cls: string; label: string }[] = [
  { mark: "free", cls: "bg-brand", label: "free" },
  { mark: "lost", cls: "border-[1.5px] border-dashed border-brand", label: "free normally, not that week" },
  { mark: "extra", cls: "bg-[#ff7a7a]", label: "extra free that week" },
];
const POSTED_TIP = "Hours as they were when this week was published, the same ones the Schedule page uses.";

/** One student's normal week and different weeks, one line each, bars per day. Read only: only the student changes them. */
function FreeStrips({ s }: { s: Student }) {
  const bar = (a: number, b: number) => ({ left: `${((a % PER_DAY) / PER_DAY) * 100}%`, width: `${((b - a + 1) / PER_DAY) * 100}%` });
  const line = (key: string, label: ReactNode, sub: string, slots: string) => {
    const marks = compareToNormal(slots, s.normal);
    return [
      <div key={`${key}-l`} className="min-w-0 pr-2 text-sm font-semibold">{label}<span className="block truncate text-xs font-normal text-muted">{sub}</span></div>,
      ...DAYS.map((d, day) => (
        // same box as By student on the Schedule page, faint line every hour
        <div key={`${key}-${d}`} className="relative h-6 overflow-hidden rounded-md border border-line bg-white"
          style={{ backgroundImage: `repeating-linear-gradient(to right, transparent 0 calc(${200 / PER_DAY}% - 1px), #f0f0f0 calc(${200 / PER_DAY}% - 1px) ${200 / PER_DAY}%)` }}>
          {MARKS.flatMap(({ mark, cls }) =>
            stretches(marks.flatMap((m, i) => (m === mark && Math.floor(i / PER_DAY) === day ? [i] : []))).map(([a, b]) => (
              <span key={`${mark}${a}`} title={`${d} ${times(a, b)}`} className={cn("absolute inset-y-0.5 rounded-sm", cls)} style={bar(a, b)} />
            )))}
        </div>
      )),
      <div key={`${key}-h`} className="text-right text-xs text-muted tabular-nums">{hours(slots)} h</div>,
    ];
  };
  return (
    <div className="overflow-x-auto">
      <div className="grid min-w-[640px] grid-cols-[170px_repeat(5,1fr)_60px] items-center gap-x-1.5 gap-y-1">
        <span />
        {DAYS.map((d) => <div key={d} className="text-center text-xs font-semibold text-muted">{d}</div>)}
        <div className="text-right text-xs font-semibold text-muted">free</div>
        {line("normal", "Normal week", "every week", s.normal)}
        {s.changes.length > 0 && <div className="col-span-full my-1 border-t border-line" />}
        {s.changes.flatMap((c) => line(c.week,
          <>{weekLabel(c.week)}{c.posted && <span title={POSTED_TIP} className="ml-1.5 cursor-help"><Pill tone="ok">Posted</Pill></span>}</>,
          c.note ?? "no note", c.slots))}
      </div>
      <div className="mt-2.5 flex flex-wrap items-center gap-3 text-xs text-muted">
        {MARKS.map(({ mark, cls, label }) => <span key={mark} className="flex items-center gap-1.5"><span className={cn("h-3 w-5 rounded-sm", cls)} />{label}</span>)}
        <span className="flex items-center gap-1.5"><span className="h-3 w-5 rounded-sm border border-line bg-white" />not free</span>
        <span>· 8 AM – 5 PM · hover a bar for its times</span>
      </div>
    </div>
  );
}
