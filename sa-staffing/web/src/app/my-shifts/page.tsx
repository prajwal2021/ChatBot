"use client";
import { useState, type CSSProperties } from "react";
import { Shell } from "@/components/shell";
import { Button, Card, Confirm, ErrorBox, inputCls, useToast } from "@/components/ui";
import { api, useApi } from "@/lib/api";
import { centralNow, clock, elapsed, PER_DAY, times, type Now } from "@/lib/slots";
import { cn } from "@/lib/utils";

type Stretch = { first: number; last: number }; // slots, both included, on one day
type Open = Stretch & { best: [number, number] }; // best: the longest part this student may take, first and last slot
type Week = { week: string; published: boolean; shifts: (Stretch & { can_drop: boolean })[]; open: Open[] };
type Shifts = { weeks: Week[]; notice_hours: number }; // this week, then next

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri"];
const HOURS = ["8a", "9a", "10a", "11a", "12p", "1p", "2p", "3p", "4p"];
const HOUR_LINES: CSSProperties = { // a grey line at the bottom of each hour
  backgroundImage: "linear-gradient(to bottom, transparent calc(100% - 1px), #e5e5e5 calc(100% - 1px))",
  backgroundSize: `100% calc(100% / ${HOURS.length})`,
};

/** Day `day` (0 = Mon) of the week. In UTC, so the browser's time zone can't shift it. */
function dayOf(week: string, day: number): Date {
  const d = new Date(`${week}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + day);
  return d;
}
const date = (week: string, day: number) => dayOf(week, day).toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" }); // "Dec 17"
const isToday = (week: string, day: number, now: Now) => dayOf(week, day).toISOString().slice(0, 10) === now.date;

/** "Thu Dec 17, 10:00–12:00". */
const label = (week: string, s: Stretch) => `${DAYS[Math.floor(s.first / PER_DAY)]} ${date(week, Math.floor(s.first / PER_DAY))}, ${times(s.first, s.last)}`;

const started = (week: string, slot: number, now: Now) => elapsed(week, Math.floor(slot / PER_DAY), now) >= slot % PER_DAY;

/** Top and height of a block, as shares of the day's column. */
const place = (s: Stretch, minPx = 0): CSSProperties => ({
  top: `${((s.first % PER_DAY) / PER_DAY) * 100}%`,
  height: `max(calc(${((s.last - s.first + 1) / PER_DAY) * 100}% - 2px), ${minPx}px)`,
});

/** The student's landing page: their shifts this week and next as a calendar, and open spots to pick up. */
export default function MyShiftsPage() {
  const toast = useToast();
  const { data, error, setData, reload } = useApi<Shifts>("/api/shifts", true);
  const [tab, setTab] = useState(0); // 0 this week, 1 next
  const [sel, setSel] = useState<string | null>(null); // "m-<first>" your shift, "o-<first>" an open spot
  const [busy, setBusy] = useState(false);
  const [part, setPart] = useState<Stretch | null>(null); // the hours chosen in the open spot; null = its best part
  const [err, setErr] = useState<string | null>(null); // why the last pick-up was refused
  const [asking, setAsking] = useState(false); // the "Drop this shift?" box is open

  if (error) return <Shell role="sa"><ErrorBox>{error}</ErrorBox></Shell>;
  if (!data) return <Shell role="sa"><p className="text-sm text-muted">Loading…</p></Shell>;

  const now = centralNow();
  const w = data.weeks[tab];
  const next = data.weeks.flatMap((x) => x.shifts.map((s) => ({ week: x.week, ...s }))).find((s) => !started(s.week, s.first, now));
  const hours = w.shifts.reduce((n, s) => n + s.last - s.first + 1, 0) / 2;
  const chosen = sel && (sel[0] === "m" ? w.shifts : w.open).find((s) => s.first === +sel.slice(2));
  const spot = sel?.[0] === "o" ? (chosen as Open | undefined) : undefined;
  // the spot can shrink after a reload: a choice that no longer fits goes back to the best part
  const take = spot && (part && part.last <= spot.last ? part : { first: spot.best[0], last: spot.best[1] });
  const select = (s: string | null) => { setSel(s); setPart(null); setErr(null); };

  const pickup = async (o: Stretch) => {
    setBusy(true);
    setErr(null);
    try {
      setData(await api<Shifts>(`/api/shifts/${w.week}/pickup`, { body: { first: o.first, last: o.last } }));
      select(null);
      toast(`Picked up ${label(w.week, o)}`);
    } catch (e) {
      const msg = (e as Error).message;
      setErr(msg === "Already covered" ? "Someone else got it first" : msg);
      reload(); // the spot may be gone, or the week unposted: show what's true now
    } finally {
      setBusy(false);
    }
  };

  const drop = async (s: Stretch) => {
    setBusy(true);
    try {
      setData(await api<Shifts>(`/api/shifts/${w.week}/drop`, { body: { first: s.first, last: s.last } }));
      toast("Dropped. Ceasar has been told.");
    } catch (e) {
      toast((e as Error).message);
      reload();
    } finally {
      select(null);
      setBusy(false);
    }
  };

  return (
    <Shell role="sa">
      <div className="mx-auto max-w-[980px]">
        <div className="mb-1.5 flex flex-wrap items-center gap-3">
          <h1 className="text-xl font-bold">My shifts</h1>
          <div className="ml-auto flex gap-1.5">
            {["This week", "Next week"].map((t, i) => (
              <button key={t} onClick={() => { setTab(i); select(null); }} aria-pressed={i === tab}
                className={cn("h-8 rounded-md px-3 text-[13px] font-semibold", i === tab ? "bg-black text-white" : "bg-neutral-200")}>
                {t}
              </button>
            ))}
          </div>
        </div>
        <p className="mb-3.5 text-sm text-muted">
          {next && <><b className="text-ink">Next shift:</b> {label(next.week, next)} · </>}Week of {date(w.week, 0)}{w.published && ` · ${hours} h`}
        </p>
        <div className="mb-2.5 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
          <span className="inline-flex items-center gap-1.5"><i className="size-3.5 rounded-[3px] bg-[#1a1a1a]" />Your shift</span>
          <span className="inline-flex items-center gap-1.5"><i className="size-3.5 rounded-[3px] border-2 border-dashed border-brand" />Open: you can pick it up</span>
          <span className="inline-flex items-center gap-1.5"><i className="size-3.5 rounded-[3px] bg-[#8a8a8a]" />Already done</span>
        </div>

        <Card className="overflow-hidden">
          {!w.published ? (
            <p className="px-5 py-14 text-center text-sm text-muted">Not posted yet. You&apos;ll get a text when he does.</p>
          ) : (
            <>
              <div className="grid grid-cols-[30px_repeat(5,1fr)] border-b border-line sm:grid-cols-[48px_repeat(5,1fr)]">
                <div />
                {DAYS.map((d, i) => (
                  <div key={d} className={cn("px-0.5 py-2 text-center text-[11px] font-semibold sm:px-1.5 sm:py-2.5 sm:text-[13px]", isToday(w.week, i, now) && "text-brand")}>
                    {d}<small className="block font-normal text-muted">{dayOf(w.week, i).getUTCDate()}</small>
                  </div>
                ))}
              </div>
              <div className="grid grid-cols-[30px_repeat(5,1fr)] sm:grid-cols-[48px_repeat(5,1fr)]">
                <div>
                  {HOURS.map((h) => (
                    <div key={h} className="h-10 -translate-y-[7px] pr-[3px] text-right text-[9px] text-muted sm:h-14 sm:pr-1.5 sm:text-[11px]">{h}</div>
                  ))}
                </div>
                {DAYS.map((d, i) => {
                  const gone = elapsed(w.week, i, now);
                  const today = isToday(w.week, i, now);
                  return (
                    <div key={d} style={HOUR_LINES} className={cn("relative h-[360px] border-l border-line sm:h-[504px]", today && "bg-[#fff5f5]")}>
                      {gone > 0 && <div className="pointer-events-none absolute inset-x-0 top-0 bg-black/[.045]" style={{ height: `${(gone / PER_DAY) * 100}%` }} />}
                      {today && gone >= 0 && gone < PER_DAY && (
                        <div className="absolute -left-px right-0 h-0.5 bg-brand before:absolute before:-left-1 before:-top-[3px] before:size-2 before:rounded-full before:bg-brand"
                          style={{ top: `${(gone / PER_DAY) * 100}%` }} />
                      )}
                      {w.shifts.filter((s) => Math.floor(s.first / PER_DAY) === i).map((s) => (
                        <button key={s.first} onClick={() => select(`m-${s.first}`)} style={place(s)} aria-label={`Your shift ${label(w.week, s)}${started(w.week, s.first, now) ? " (started)" : ""}`}
                          className={cn("absolute inset-x-0.5 flex flex-col items-start justify-start overflow-hidden rounded-md px-[3px] py-[3px] text-left text-[10px] leading-tight text-white sm:inset-x-1 sm:px-1.5 sm:py-1 sm:text-xs",
                            started(w.week, s.first, now) ? "bg-[#8a8a8a]" : "bg-[#1a1a1a]", sel === `m-${s.first}` && "outline-2 outline-offset-1 outline-brand")}>
                          <b className="block">{times(s.first, s.last)}</b>{s.last - s.first >= 2 && `${(s.last - s.first + 1) / 2} h`}
                        </button>
                      ))}
                      {w.open.filter((o) => Math.floor(o.first / PER_DAY) === i).map((o) => (
                        <button key={o.first} onClick={() => select(`o-${o.first}`)} style={place(o, 24)} aria-label={`Open spot ${label(w.week, o)}`}
                          className={cn("absolute inset-x-0.5 block overflow-hidden rounded-md border-2 border-dashed border-brand px-[3px] py-[3px] text-left text-[10px] font-semibold leading-tight text-brand sm:inset-x-1 sm:px-1.5 sm:py-1 sm:text-xs",
                            sel === `o-${o.first}` ? "bg-[#fff0f0]" : "bg-white hover:bg-[#fff0f0]")}>
                          Open<span className="hidden sm:inline"> · {times(o.first, o.last)}</span>
                        </button>
                      ))}
                    </div>
                  );
                })}
              </div>
            </>
          )}
        </Card>

        {err && <div className="mt-3.5"><ErrorBox>{err}</ErrorBox></div>}
        {chosen && (
          <Card className="mt-3.5 flex flex-wrap items-center gap-3 px-4 py-3.5">
            <span className="font-semibold">{spot ? "Open spot" : "Your shift"} · {label(w.week, chosen)}</span>
            {spot && take && (
              <>
                <TimeSelect label="From" from={spot.first} to={spot.last} value={take.first} disabled={busy}
                  onChange={(first) => { setPart({ first, last: Math.max(first, take.last) }); setErr(null); }} />
                {/* a last slot is shown as the time it ends */}
                <TimeSelect label="To" from={take.first} to={spot.last} end value={take.last} disabled={busy}
                  onChange={(last) => { setPart({ first: take.first, last }); setErr(null); }} />
                <Button variant="primary" busy={busy} onClick={() => pickup(take)}>Pick up shift</Button>
              </>
            )}
            {sel![0] === "m" && (chosen as Week["shifts"][number]).can_drop && <Button variant="ghost" busy={busy} onClick={() => setAsking(true)}>Can&apos;t make it</Button>}
            <Button onClick={() => select(null)} disabled={busy}>Close</Button>
            {spot ? <p className="w-full text-[13px] text-muted">Take all of it or only the hours you want. First to pick it up gets it.</p>
              : started(w.week, chosen.first, now) ? <p className="w-full text-[13px] text-muted">This shift has already started.</p>
              : !(chosen as Week["shifts"][number]).can_drop && <p className="w-full text-[13px] text-muted">Too late to drop: shifts can be dropped up to {data.notice_hours} h before they start. Talk to Ceasar.</p>}
          </Card>
        )}
        {asking && chosen && (
          <Confirm title="Can't make it?" ok="Drop shift" onOk={() => drop(chosen)} onClose={() => setAsking(false)}>
            Drop {label(w.week, chosen)}? Ceasar will be told.
          </Confirm>
        )}
      </div>
    </Shell>
  );
}

/** A menu of half hours from slot `from` to slot `to`. `end` shows when each one ends instead of when it starts. */
function TimeSelect({ label, from, to, value, end, disabled, onChange }: { label: string; from: number; to: number; value: number;
  end?: boolean; disabled: boolean; onChange: (slot: number) => void }) {
  return (
    <label className="flex items-center gap-1.5 text-sm">
      {label}
      <select value={value} disabled={disabled} onChange={(e) => onChange(+e.target.value)} className={cn(inputCls, "h-9 w-auto px-2")}>
        {Array.from({ length: to - from + 1 }, (_, i) => from + i).map((s) => <option key={s} value={s}>{clock((s % PER_DAY) + (end ? 1 : 0))}</option>)}
      </select>
    </label>
  );
}
