"use client";
import { ChevronLeft, ChevronRight, MessageSquare, Plus, RotateCw, SlidersHorizontal, X } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useRef, useState, type FormEvent, type PointerEvent, type ReactNode } from "react";
import { slotAt } from "@/components/free-grid";
import { Shell } from "@/components/shell";
import { Button, Card, Confirm, ErrorBox, Field, Modal, Pill, useToast } from "@/components/ui";
import { api, useApi } from "@/lib/api";
import { blockFor, hours, notFree, PER_DAY, slotLabel, stretches, times } from "@/lib/slots";
import { cn, initials } from "@/lib/utils";

type Rules = { need: number; min_slots: number; max_slots: number; gap_slots: number; cap_slots: number };
type Student = { id: number; name: string; free: string; hours: number };
type Alert = { id: number; name: string; first: number; last: number; created_at: string }; // a student dropped a shift
type View = { week: string; editable: boolean; exists: boolean; published_at: string | null; slots: number[][];
  students: Student[]; rules: Rules; alerts: Alert[];
  texts_on_publish: number; republish: boolean }; // republish: published before, so only students whose shifts changed are texted
type Block = [first: number, last: number]; // half hours on one day; first = last for a single one
type Helpers = { first: number; last: number; people: { id: number; name: string; first: number; last: number }[] };

const DAY = 864e5;
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri"];

/** Monday of this week in Texas, as "2026-12-14" (same rule as the API: Sat and Sun belong to the week that just ran). */
function thisMonday(): string {
  const today = new Date().toLocaleDateString("en-CA", { timeZone: "America/Chicago" }); // "2026-12-17"
  const d = new Date(`${today}T00:00:00Z`);
  return new Date(d.getTime() - ((d.getUTCDay() + 6) % 7) * DAY).toISOString().slice(0, 10);
}
const addWeeks = (monday: string, n: number) => new Date(Date.parse(`${monday}T00:00:00Z`) + n * 7 * DAY).toISOString().slice(0, 10);
const dayOf = (monday: string, day: number) => new Date(Date.parse(`${monday}T00:00:00Z`) + day * DAY);
const fmt = (d: Date, o: Intl.DateTimeFormatOptions) => d.toLocaleDateString("en-US", { ...o, timeZone: "UTC" });
const shortDate = (monday: string, day: number) => fmt(dayOf(monday, day), { month: "numeric", day: "numeric" });

/** "Week of Dec 21 – 25", or "Week of Dec 29 – Jan 2" across months. */
function weekRange(monday: string): string {
  const mon = dayOf(monday, 0), fri = dayOf(monday, 4);
  const end = mon.getUTCMonth() === fri.getUTCMonth() ? fmt(fri, { day: "numeric" }) : fmt(fri, { month: "short", day: "numeric" });
  return `Week of ${fmt(mon, { month: "short", day: "numeric" })} – ${end}`;
}

/** "need 2 more" / "+1 extra" / "full", as on the mockup's cells. */
const sub = (n: number, need: number) => (n < need ? `need ${need - n} more` : n > need ? `+${n - need} extra` : "full");
const hrs = (slots: number) => String(slots / 2);
/** Students on shift at times they aren't free, e.g. they changed their hours after the draft was made. */
const clashes = (v: View) => v.students.map((s) => ({ ...s, times: notFree(v.slots, s.id, s.free) })).filter((s) => s.times.length > 0);
/** "Mon 12/21, 9:00–12:00". */
const stretch = (week: string, first: number, last: number) => `${DAYS[Math.floor(first / PER_DAY)]} ${shortDate(week, Math.floor(first / PER_DAY))}, ${times(first, last)}`;

/** Half hours of one day as times: "9:00–10:30, 11:00–12:00". */
const when = (slots: number[]) => stretches(slots).map(([a, b]) => times(a, b)).join(", ");
const shiftPath = (week: string, id: number, slots: number[]) => `/api/schedule/${week}/shifts/${id}?${slots.map((s) => `slot=${s}`).join("&")}`;

export default function SchedulePage() {
  return <Shell role="manager"><Suspense><Schedule /></Suspense></Shell>;
}

function Schedule() {
  const next = useMemo(() => addWeeks(thisMonday(), 1), []);
  const asked = useSearchParams().get("week"); // a can't-make-it text links to the week of the drop
  const [week, setWeek] = useState(asked && /^\d{4}-\d{2}-\d{2}$/.test(asked) && asked <= next ? asked : next);
  const { data: v, error, setData, reload } = useApi<View>(`/api/schedule/${week}`, true);
  const [picked, setPicked] = useState<Block | null>(null);
  const [who, setWho] = useState<number | null>(null); // the student whose week the grid shows
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [rulesOpen, setRulesOpen] = useState(false);
  const [ask, setAsk] = useState<{ title: string; body: string; ok: string; run: () => void } | null>(null);
  const [texting, setTexting] = useState<number | null>(null); // the slot whose "Text free students" box is open
  const toast = useToast();

  // pressing on empty space goes back to everyone; buttons (slots, + and ✕) and dialogs keep the student picked.
  // Where the press starts counts, not the click: a drag over slots ends elsewhere. <html> itself = the page's scrollbar.
  useEffect(() => {
    if (who === null) return;
    const away = (e: MouseEvent) => {
      const at = e.target as Element;
      if (at !== document.documentElement && !at.closest("button, a, [role=dialog]")) setWho(null);
    };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [who]);

  const go = (n: number) => {
    const w = addWeeks(week, n);
    setWeek(w);
    window.history.replaceState(null, "", `?week=${w}`); // so a refresh stays on this week
    setPicked(null);
    setWho(null);
    setErr(null);
  };
  /** Every change returns the whole week, so the page just shows what comes back. */
  const act = async (path: string, method: string, done?: string) => {
    setBusy(true);
    setErr(null);
    try {
      setData(await api<View>(path, { method }));
      if (done) toast(done);
    } catch (e) {
      setErr((e as Error).message);
      reload(); // the week may have changed in another tab (e.g. published there): show it as it is now
    } finally {
      setBusy(false);
    }
  };
  /** Loads the week again before asking: students may have changed their hours since this page was opened. */
  const publish = async () => {
    setBusy(true);
    setErr(null);
    try {
      const now = await api<View>(`/api/schedule/${week}`);
      setData(now);
      const n = now.texts_on_publish, who = `${n} ${n === 1 ? "student" : "students"}`, off = clashes(now).length;
      const warn = off ? `${off} ${off === 1 ? "student is" : "students are"} scheduled when they aren't free. ` : "";
      setAsk({
        title: "Publish this week?", ok: off ? "Publish anyway" : "Publish",
        body: warn + (!now.republish ? `Students will see it, and this texts ${who} that the schedule is posted.`
          : n ? `Students will see it, and this texts ${who} whose shifts changed.`
          : "Students will see it. Nobody's shifts changed, so nobody is texted."),
        run: () => act(`/api/schedule/${week}/publish`, "POST", "Published"),
      });
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const dismiss = async (id: number) => {
    try {
      await api(`/api/schedule/alerts/${id}`, { method: "DELETE" });
    } catch (e) {
      setErr((e as Error).message);
    }
    reload();
  };
  const redraft = () => setAsk({
    title: "Start over?", ok: "Redraft",
    body: "Your changes to this week will be lost. The week is drafted again from everyone's free hours and the current draft rules.",
    run: () => act(`/api/schedule/${week}/redraft`, "POST", "Draft rebuilt from everyone's free hours"),
  });

  const shown = v && v.week === week ? v : undefined; // the old week's data stays in memory while the new one loads
  const need = shown?.rules.need ?? 7;
  // a slot is always picked, so the side panel is never empty: the first short one, else Monday 8:00
  const short = Math.max(0, shown?.slots.findIndex((p) => p.length < need) ?? 0);
  const block: Block = picked ?? [short, short];
  const open = shown?.editable && shown.exists && !shown.published_at;
  const off = open ? clashes(shown) : []; // drafts only: once published, Ceasar has already decided
  const published = shown?.published_at &&
    new Date(shown.published_at).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZone: "America/Chicago" });

  return (
    <>
      <div className="mb-3.5 flex flex-wrap items-center gap-2.5">
        <h1 className="text-xl font-bold">Schedule</h1>
        <div className="flex h-9 items-center rounded-lg border border-neutral-300 bg-white font-semibold">
          <button onClick={() => go(-1)} disabled={busy} aria-label="Previous week" className="h-full rounded-l-lg px-2 hover:bg-subtle disabled:opacity-30"><ChevronLeft className="size-4" /></button>
          <span className="px-1 text-sm">{weekRange(week)}</span>
          <button onClick={() => go(1)} disabled={busy || week >= next} aria-label="Next week" className="h-full rounded-r-lg px-2 hover:bg-subtle disabled:opacity-30">
            <ChevronRight className="size-4" />
          </button>
        </div>
        {shown && (published ? <Pill tone="ok">Published {published}</Pill>
          : !shown.editable ? <Pill tone="muted">Read only</Pill> : <Pill tone="wait">Proposed · not published</Pill>)}
        <div className="ml-auto flex flex-wrap gap-2">
          <Button onClick={() => setRulesOpen(true)}><SlidersHorizontal className="size-4" />Draft rules</Button>
          {open && <Button variant="ghost" onClick={redraft} disabled={busy}><RotateCw className="size-4" />Redraft</Button>}
          {open && <Button variant="primary" busy={busy} onClick={publish}>Accept &amp; publish</Button>}
          {published && shown.editable && (
            <Button busy={busy} onClick={() => act(`/api/schedule/${week}/unpublish`, "POST", "Unpublished: edit, then publish again")}>Unpublish</Button>
          )}
        </div>
      </div>

      {(error || err) && <div className="mb-3.5"><ErrorBox>{err ?? error}</ErrorBox></div>}

      {shown && !shown.exists && <Card className="p-6 text-sm text-muted">No schedule was made for this week.</Card>}

      {shown?.exists && (
        <>
          {shown.alerts.length > 0 && (
            <Card className="mb-3.5 divide-y divide-line">
              {shown.alerts.map((a) => (
                <div key={a.id} className="flex items-center gap-2 px-3.5 py-2.5 text-sm">
                  <span className="size-2 flex-none rounded-full bg-brand" />
                  <span className="flex-1"><b>{a.name}</b> can&apos;t make {stretch(shown.week, a.first, a.last)}
                    <span className="text-muted"> · {new Date(a.created_at).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZone: "America/Chicago" })}</span></span>
                  <button onClick={() => dismiss(a.id)} aria-label={`Dismiss: ${a.name} can't make ${stretch(shown.week, a.first, a.last)}`}
                    className="px-1 text-neutral-400 hover:text-brand"><X className="size-4" strokeWidth={3} /></button>
                </div>
              ))}
            </Card>
          )}
          {off.length > 0 && (
            <div className="mb-3.5"><ErrorBox>
              <b>Scheduled when they aren&apos;t free.</b>{" "}Change them by hand, or Redraft to start over from everyone&apos;s current hours.
              {off.map((s) => <span key={s.id} className="block"><b>{s.name}</b>: {s.times.map(([a, b]) => stretch(shown.week, a, b)).join(" · ")}</span>)}
            </ErrorBox></div>
          )}
          <Stats view={shown} need={need} />
          <div className="flex flex-col gap-3.5 min-[900px]:flex-row min-[900px]:items-start">
            <Grid view={shown} need={need} selected={block} onSelect={setPicked} who={who} onClear={() => setWho(null)} />
            <Panel view={shown} block={block} busy={busy} who={who} onWho={(id) => setWho(who === id ? null : id)}
              // pin the block first: once it fills, "the first short slot" would move the panel elsewhere
              onAdd={(s, slots, notFree) => {
                setPicked(block);
                const run = () => act(shiftPath(week, s.id, slots), "PUT");
                const at = `${DAYS[Math.floor(slots[0] / PER_DAY)]} ${when(slots)}`;
                // not free or at the hour cap is allowed (Ceasar's call), but asked first so it's never a misclick
                const capH = shown.rules.cap_slots / 2, after = s.hours + slots.length / 2;
                const why = [notFree && `${s.name} marked ${at} as not free.`,
                  after > capH && `This puts ${s.name} at ${after} h this week (the cap is ${capH} h).`].filter(Boolean);
                if (why.length) setAsk({ title: `Add ${s.name}?`, ok: "Add anyway", run,
                  body: `${why.join(" ")} Add them to ${at} anyway?` });
                else run();
              }}
              onRemove={(id, slots) => { setPicked(block); act(shiftPath(week, id, slots), "DELETE"); }}
              onText={(slot) => { setPicked(block); setTexting(slot); }} />
          </div>
          <ByStudent view={shown} />
        </>
      )}

      {ask && <Confirm title={ask.title} ok={ask.ok} onOk={ask.run} onClose={() => setAsk(null)}>{ask.body}</Confirm>}
      {texting !== null && shown && <TextDialog week={shown.week} slot={texting} onClose={() => setTexting(null)}
        onSent={(n) => { setTexting(null); toast(`Texted ${n} ${n === 1 ? "student" : "students"}`); }} />}
      {rulesOpen && <RulesDialog onClose={() => setRulesOpen(false)} onSaved={() => { setRulesOpen(false); toast("Draft rules saved"); reload(); }} />}
    </>
  );
}

function Stats({ view, need }: { view: View; need: number }) {
  const short = view.slots.reduce((t, p) => t + Math.max(0, need - p.length), 0); // missing person-half-hours
  const extra = view.slots.reduce((t, p) => t + Math.max(0, p.length - need), 0);
  const scheduled = view.students.filter((s) => s.hours > 0).length;
  const tiles = [
    { label: `Hours short of ${need}`, value: hrs(short), red: true },
    { label: `Extra hours (above ${need})`, value: hrs(extra) },
    { label: "Students scheduled", value: `${scheduled} / ${view.students.length}` },
    { label: "Can't make it", value: String(view.alerts.length), red: view.alerts.length > 0 },
  ];
  return (
    <div className="mb-3.5 grid grid-cols-2 gap-3 min-[900px]:grid-cols-4">
      {tiles.map((t) => (
        <Card key={t.label} className="p-3.5">
          <span className="text-xs text-muted">{t.label}</span>
          <b className={cn("block text-[22px]", t.red && "text-brand")}>{t.value}</b>
        </Card>
      ))}
    </div>
  );
}

function Grid({ view, need, selected, onSelect, who, onClear }: { view: View; need: number; selected: Block; onSelect: (b: Block) => void; who: number | null; onClear: () => void }) {
  const from = useRef<number | null>(null); // where the block starts
  const dragging = useRef(false);
  /** Pick one half hour, or stretch the block from where it started to `i`, always on the day it started. */
  const pick = (i: number, extend: boolean) => {
    if (!extend || from.current === null) from.current = i;
    const a = from.current, b = Math.floor(a / PER_DAY) * PER_DAY + (i % PER_DAY);
    onSelect([Math.min(a, b), Math.max(a, b)]);
  };
  const start = (e: PointerEvent<HTMLDivElement>) => {
    const i = slotAt(e);
    if (i === null || e.button !== 0 || e.pointerType === "touch") return; // a finger scrolls the page; its taps arrive as clicks
    e.currentTarget.setPointerCapture(e.pointerId); // keep getting moves, and the release, outside the grid too
    dragging.current = true;
    pick(i, e.shiftKey);
  };
  const move = (e: PointerEvent<HTMLDivElement>) => {
    const i = dragging.current ? slotAt(e) : null;
    if (i !== null) pick(i, true);
  };
  const stop = () => { dragging.current = false; };
  const student = view.students.find((s) => s.id === who);
  return (
    <Card className="min-w-0 flex-1 overflow-x-auto p-3.5">
      <div onPointerDown={start} onPointerMove={move} onPointerUp={stop} onPointerCancel={stop}
        className="grid min-w-[480px] grid-cols-[44px_repeat(5,1fr)] gap-[5px]">
        <span />
        {DAYS.map((d, day) => (
          <div key={d} className="self-center text-center text-xs font-semibold text-muted">{d} <span className="font-normal">{shortDate(view.week, day)}</span></div>
        ))}
        {Array.from({ length: PER_DAY }, (_, n) => (
          <Row key={n} n={n} view={view} need={need} selected={selected} onPick={pick} student={student} />
        ))}
      </div>
      <div className="mt-2.5 flex flex-wrap items-center gap-2.5 text-xs text-muted">
        {student ? (
          <>
            <button onClick={onClear} className="font-semibold text-brand hover:underline">{student.name}&apos;s week · Show everyone</button>
            <span className="rounded-full bg-brand px-2.5 py-0.5 text-[11px] font-bold text-white">scheduled</span>
            <span className="rounded-full bg-neutral-300 px-2.5 py-0.5 text-[11px] font-bold text-ink">free</span>
            <span className="rounded-full border border-line bg-white px-2.5 py-0.5 text-[11px] font-bold text-neutral-400">not free</span>
          </>
        ) : (
          <>
            <span className="rounded-full bg-brand px-2.5 py-0.5 text-[11px] font-bold text-white">under {need}</span>
            <span className="rounded-full border border-line bg-white px-2.5 py-0.5 text-[11px] font-bold text-neutral-600">exactly {need}</span>
            <span className="rounded-full bg-[#1a1a1a] px-2.5 py-0.5 text-[11px] font-bold text-white">extra</span>
          </>
        )}
        <span>· Minimum {need} per half hour, 8 AM – 5 PM · {view.published_at && view.editable ? "Unpublish to change who's on" : "click a half hour, or drag over several, to change who's on"}</span>
      </div>
    </Card>
  );
}

function Row({ n, view, need, selected, onPick, student }: { n: number; view: View; need: number; selected: Block; onPick: (i: number, extend: boolean) => void; student?: Student }) {
  const h = 8 + n / 2;
  return (
    <>
      <span className="self-center text-center text-xs font-semibold text-muted">{n % 2 ? "" : `${h > 12 ? h - 12 : h}${h >= 12 ? "p" : "a"}`}</span>
      {DAYS.map((_, day) => {
        const i = day * PER_DAY + n, count = view.slots[i].length, short = count < need, extra = count > need;
        const on = i >= selected[0] && i <= selected[1];
        // with a student picked, the colors mean the same as in "By student"
        const theirs = student && (view.slots[i].includes(student.id) ? "scheduled" : student.free[i] === "1" ? "free" : "not free");
        const red = theirs ? theirs === "scheduled" : short, black = !theirs && extra;
        return (
          <button key={i} data-i={i} onClick={(e) => onPick(i, e.shiftKey)} aria-label={`${slotLabel(i)}, ${count} ${count === 1 ? "person" : "people"}${theirs ? `, ${student.name} ${theirs}` : ""}`} aria-pressed={on}
            className={cn("rounded-lg border px-1 py-1.5 text-center text-[15px] leading-tight font-extrabold select-none",
              red ? "border-brand bg-brand text-white" : black ? "border-[#1a1a1a] bg-[#1a1a1a] text-white"
                : theirs === "free" ? "border-neutral-300 bg-neutral-300 text-ink" : theirs ? "border-line bg-white text-neutral-400" : "border-line bg-white text-ink",
              on && cn("outline-[3px] outline-offset-2 outline-solid", red ? "outline-black" : "outline-brand"))}>
            {count}
            <small className={cn("block text-[10.5px] font-medium", red ? "text-[#ffd6d6]" : black ? "text-[#bbb]" : theirs === "free" ? "text-neutral-700" : "text-[#888]")}>{theirs ?? sub(count, need)}</small>
          </button>
        );
      })}
    </>
  );
}

/** Each student's week at a glance: red = scheduled, gray = free but not scheduled, white = not free. Read-only. */
function ByStudent({ view }: { view: View }) {
  const bar = (a: number, b: number) => ({ left: `${((a % PER_DAY) / PER_DAY) * 100}%`, width: `${((b - a + 1) / PER_DAY) * 100}%` });
  const students = [...view.students].sort((a, b) => a.name.localeCompare(b.name));
  return (
    <Card className="mt-3.5 overflow-x-auto p-3.5">
      <h2 className="mb-2 text-base font-bold">By student</h2>
      <div className="grid min-w-[640px] grid-cols-[160px_repeat(5,1fr)] items-center gap-x-[5px] gap-y-1.5">
        <span />
        {DAYS.map((d, day) => (
          <div key={d} className="text-center text-xs font-semibold text-muted">{d} <span className="font-normal">{shortDate(view.week, day)}</span></div>
        ))}
        {students.map((s) => {
          const mine = view.slots.flatMap((people, i) => (people.includes(s.id) ? [i] : []));
          const on = new Set(mine);
          const free = [...s.free].flatMap((c, i) => (c === "1" && !on.has(i) ? [i] : []));
          return [
            <div key={s.id} className="flex min-w-0 items-baseline gap-1.5 pr-1">
              <span className="truncate text-sm">{s.name}</span>
              <span className="flex-none text-xs text-muted">{s.hours} h</span>
            </div>,
            ...DAYS.map((d, day) => {
              const today = (i: number) => Math.floor(i / PER_DAY) === day;
              return (
                // faint lines every hour so a bar's time can be read without hovering
                <div key={`${s.id}-${d}`} className="relative h-6 overflow-hidden rounded-md border border-line bg-white"
                  style={{ backgroundImage: `repeating-linear-gradient(to right, transparent 0 calc(${200 / PER_DAY}% - 1px), #f0f0f0 calc(${200 / PER_DAY}% - 1px) ${200 / PER_DAY}%)` }}>
                  {stretches(free.filter(today)).map(([a, b]) => (
                    <span key={`f${a}`} className="absolute inset-y-0 bg-neutral-200" style={bar(a, b)} />
                  ))}
                  {stretches(mine.filter(today)).map(([a, b]) => (
                    <span key={`s${a}`} title={`${s.name}: ${d} ${times(a, b)}`} className="absolute inset-y-0.5 rounded-sm bg-brand" style={bar(a, b)} />
                  ))}
                </div>
              );
            }),
          ];
        })}
      </div>
      <div className="mt-2.5 flex flex-wrap items-center gap-3 text-xs text-muted">
        <span className="flex items-center gap-1.5"><span className="h-3 w-5 rounded-sm bg-brand" />scheduled</span>
        <span className="flex items-center gap-1.5"><span className="h-3 w-5 rounded-sm bg-neutral-200" />free, not scheduled</span>
        <span className="flex items-center gap-1.5"><span className="h-3 w-5 rounded-sm border border-line bg-white" />not free</span>
        <span>· 8 AM – 5 PM · hover a bar for its times</span>
      </div>
    </Card>
  );
}

/** Who is on the picked half hours, and who could be. With one half hour picked, the "for part" groups are always empty. */
function Panel({ view, block: [first, last], busy, who, onWho, onAdd, onRemove, onText }: { view: View; block: Block; busy: boolean; who: number | null; onWho: (id: number) => void;
  onAdd: (s: Student, slots: number[], notFree: boolean) => void; onRemove: (id: number, slots: number[]) => void; onText: (slot: number) => void }) {
  const need = view.rules.need, capH = view.rules.cap_slots / 2;
  const day = Math.floor(first / PER_DAY), block = Array.from({ length: last - first + 1 }, (_, k) => first + k), one = first === last;
  const count = (i: number) => view.slots[i].length;
  const uneven = block.filter((i) => count(i) !== need), short = block.find((i) => count(i) < need);
  // back-to-back half hours with the same count share a line
  const gaps = uneven.reduce<number[][]>((out, i) => {
    const run = out.at(-1);
    if (run && run.at(-1) === i - 1 && count(i) === count(i - 1)) run.push(i);
    else out.push([i]);
    return out;
  }, []);
  const people = view.students.map((s) => ({ s, ...blockFor(view.slots, block, s.id, s.free) }));
  type P = (typeof people)[number];
  const fewest = (a: P, b: P) => a.s.hours - b.s.hours || a.s.name.localeCompare(b.s.name);
  const all = people.filter((p) => p.on.length === block.length);
  const part = people.filter((p) => p.on.length > 0 && p.on.length < block.length);
  const off = people.filter((p) => p.on.length === 0).sort(fewest);
  const free = off.filter((p) => !p.ask && p.add.length === block.length);
  const freePart = off.filter((p) => !p.ask && p.add.length < block.length);
  const notFree = off.filter((p) => p.ask);
  const edit = view.editable && !view.published_at; // a published week is locked until Unpublish

  const person = ({ s, on, add, ask }: P, note?: string) => {
    const clash = edit ? on.filter((i) => s.free[i] !== "1") : [];
    const notes = [note, clash.length > 0 && (clash.length === block.length ? "not free then" : `not free ${when(clash)}`),
      on.length === 0 && s.hours >= capH && `at ${capH} h`].filter(Boolean).join(" · ");
    return (
      <Person key={s.id} s={s} on={who === s.id} onClick={() => onWho(s.id)} red={on.length > 0} dim={on.length === 0 && ask} note={notes} action={edit && (
        <>
          {add.length > 0 && (
            <button onClick={() => onAdd(s, add, ask)} disabled={busy} aria-label={`Add ${s.name} to ${DAYS[day]} ${when(add)}`}
              className="rounded-md border-[1.5px] border-brand bg-white px-1.5 py-0.5 text-brand hover:bg-brand-soft"><Plus className="size-3.5" strokeWidth={3} /></button>
          )}
          {on.length > 0 && (
            <button onClick={() => onRemove(s.id, on)} disabled={busy} aria-label={`Remove ${s.name} from ${DAYS[day]} ${when(on)}`}
              className="px-1 text-neutral-400 hover:text-brand"><X className="size-4" strokeWidth={3} /></button>
          )}
        </>
      )} />
    );
  };

  return (
    <Card className="p-3.5 min-[900px]:sticky min-[900px]:top-4 min-[900px]:w-[300px] min-[900px]:flex-none">
      <h2 className="text-base font-bold">{DAYS[day]} {shortDate(view.week, day)} · {times(first, last)}</h2>
      <div className="text-xs text-muted">
        {one ? `${count(first)} of ${need}` : `${hrs(block.length)} h`}{gaps.length === 0 && " · full"}
        {gaps.map((run) => (
          <span key={run[0]} className={cn(!one && "block")}>{one ? " · " : `${when(run)}: `}
            <b className={cn(count(run[0]) < need && "text-brand")}>{sub(count(run[0]), need)}</b></span>
        ))}
      </div>
      {view.published_at && view.editable && short !== undefined && (
        <Button variant="ghost" className="mt-2.5 w-full" onClick={() => onText(short)}><MessageSquare className="size-4" />Text free students</Button>
      )}
      <Section title={`${one ? "On shift" : "On the whole time"} (${all.length})`} empty="Nobody yet">{all.map((p) => person(p))}</Section>
      {part.length > 0 && <Section title={`On for part (${part.length})`}>{part.map((p) => person(p, `on ${when(p.on)}`))}</Section>}
      <Section title={`${one ? "Free, not scheduled" : "Free the whole time"} (${free.length})`} empty={`Nobody else is free ${one ? "this half hour" : "the whole time"}`}>
        {free.map((p) => person(p))}
      </Section>
      {freePart.length > 0 && <Section title={`Free for part (${freePart.length})`}>{freePart.map((p) => person(p, `free ${when(p.add)}`))}</Section>}
      {notFree.length > 0 && <Section title={`Not free (${notFree.length})`}>{notFree.map((p) => person(p))}</Section>}
    </Card>
  );
}

function Section({ title, empty, children }: { title: string; empty?: string; children: ReactNode[] }) {
  return (
    <>
      <h3 className="mt-3 mb-1 text-[11px] font-bold tracking-[.04em] text-muted uppercase">{title}</h3>
      {children.length ? children : <div className="text-xs text-muted">{empty}</div>}
    </>
  );
}

function Person({ s, on, onClick, red, dim, note, action }: { s: Student; on: boolean; onClick: () => void; red?: boolean; dim?: boolean; note?: string; action: ReactNode }) {
  return (
    <div className={cn("flex items-center gap-2 rounded-lg px-1 py-1.5", on ? "bg-brand-soft" : cn("hover:bg-[#fafafa]", dim && "opacity-60"))}>
      <button onClick={onClick} aria-pressed={on} title={`Show ${s.name}'s week`} className="flex min-w-0 flex-1 items-center gap-2 text-left">
        <span className={cn("flex size-7 flex-none items-center justify-center rounded-full text-[11px] font-bold text-white", red ? "bg-brand" : "bg-[#333]")}>
          {initials(s.name)}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm">{s.name}</span>
          <span className="block text-xs text-muted">{s.hours} h scheduled · {hours(s.free)} h free{note && ` · ${note}`}</span>
        </span>
      </button>
      {action}
    </div>
  );
}

/** Text free students: who could fill the short stretch around `slot`, all ticked; Ceasar can untick before sending. */
function TextDialog({ week, slot, onClose, onSent }: { week: string; slot: number; onClose: () => void; onSent: (n: number) => void }) {
  const { data, error } = useApi<Helpers>(`/api/schedule/${week}/helpers/${slot}`);
  const [off, setOff] = useState<Set<number>>(new Set()); // unticked
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const ticked = data?.people.filter((p) => !off.has(p.id)) ?? [];

  const send = async () => {
    if (!data) return;
    setBusy(true);
    setErr(null);
    try {
      const r = await api<{ sent: number }>(`/api/schedule/${week}/text`, { body: { first: data.first, last: data.last, user_ids: ticked.map((p) => p.id) } });
      onSent(r.sent);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal title="Text free students" onClose={onClose}>
      {(error || err) && <div className="mb-3"><ErrorBox>{err ?? error}</ErrorBox></div>}
      {data && (
        <>
          <p className="mb-2 text-sm text-muted">Short: {stretch(week, data.first, data.last)}. Each gets the part they&apos;re free for; first to pick it up gets it.</p>
          {data.people.length === 0 ? <p className="py-3 text-sm text-muted">Nobody can take any of it: they must be signed up, free then, under the weekly cap, and free long enough for the shortest shift.</p> : (
            <div className="max-h-72 overflow-y-auto">
              {data.people.map((p) => (
                <label key={p.id} className="flex cursor-pointer items-center gap-2.5 rounded-lg px-1 py-1.5 hover:bg-[#fafafa]">
                  <input type="checkbox" className="accent-brand" checked={!off.has(p.id)}
                    onChange={() => setOff((o) => { const n = new Set(o); if (n.has(p.id)) n.delete(p.id); else n.add(p.id); return n; })} />
                  <span className="flex-1 text-sm">{p.name}</span>
                  <span className="text-xs text-muted">{times(p.first, p.last)}</span>
                </label>
              ))}
            </div>
          )}
          <div className="mt-4 flex justify-end gap-2">
            <Button onClick={onClose}>Cancel</Button>
            <Button variant="primary" busy={busy} disabled={ticked.length === 0} onClick={send}>Send to {ticked.length}</Button>
          </div>
        </>
      )}
    </Modal>
  );
}

/** Ceasar's draft rules, shown in hours. Saved in half-hour slots. */
function RulesDialog({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const { data: rules, error } = useApi<Rules>("/api/schedule/rules");
  const [form, setForm] = useState<Record<keyof Rules, string> | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const f = form ?? (rules && {
    need: String(rules.need), min_slots: String(rules.min_slots / 2), max_slots: String(rules.max_slots / 2),
    gap_slots: String(rules.gap_slots / 2), cap_slots: String(rules.cap_slots / 2),
  });
  const set = (k: keyof Rules) => (e: React.ChangeEvent<HTMLInputElement>) => f && setForm({ ...f, [k]: e.target.value });

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!f) return;
    setBusy(true);
    setErr(null);
    const slots = (k: keyof Rules) => Math.round(Number(f[k]) * 2);
    try {
      await api("/api/schedule/rules", { method: "PUT", body: {
        need: Math.round(Number(f.need)), min_slots: slots("min_slots"), max_slots: slots("max_slots"),
        gap_slots: slots("gap_slots"), cap_slots: slots("cap_slots") } });
      onSaved();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal title="Draft rules" onClose={onClose}>
      {(error || err) && <div className="mb-3"><ErrorBox>{err ?? error}</ErrorBox></div>}
      {f && (
        <form onSubmit={save} className="space-y-3">
          <Field label="People per slot" type="number" min={1} max={30} step={1} required value={f.need} onChange={set("need")} />
          <div className="grid grid-cols-2 gap-3">
            <Field label="Shortest shift (h)" type="number" min={0.5} max={9} step={0.5} required value={f.min_slots} onChange={set("min_slots")} />
            <Field label="Longest shift (h)" type="number" min={0.5} max={9} step={0.5} required value={f.max_slots} onChange={set("max_slots")} />
          </div>
          <Field label="Gap between shifts on the same day (h)" type="number" min={0.5} max={8} step={0.5} required value={f.gap_slots} onChange={set("gap_slots")} />
          <Field label="Most hours a week per student" type="number" min={0.5} max={29} step={0.5} required value={f.cap_slots} onChange={set("cap_slots")} />
          {Number(f.cap_slots) > 20 && <ErrorBox>Only allowed on breaks and in summer. F-1/J-1 students must stay at 20.</ErrorBox>}
          <p className="text-xs text-muted">Applies to new drafts. Press Redraft to use it on this week.</p>
          <div className="flex justify-end gap-2 pt-1">
            <Button type="button" onClick={onClose}>Cancel</Button>
            <Button type="submit" variant="primary" busy={busy}>Save</Button>
          </div>
        </form>
      )}
    </Modal>
  );
}
