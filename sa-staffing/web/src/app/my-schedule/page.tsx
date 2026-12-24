"use client";
import { Plus } from "lucide-react";
import { useState } from "react";
import { FreeGrid } from "@/components/free-grid";
import { Shell } from "@/components/shell";
import { Button, Card, ErrorBox, Field, inputCls, Modal, useToast } from "@/components/ui";
import { api, useApi } from "@/lib/api";
import { hours, missingHours, SAME, weekMarks, withNormal } from "@/lib/slots";
import { cn, weekLabel } from "@/lib/utils";

type Week = { week: string; slots: string; note: string | null }; // week: "normal" or its Monday, "2026-12-14"
type Free = { this_week: string; normal: string; weeks: Week[]; // weeks: different weeks, posted ones left out
  posted: string[]; has_posted_shifts: boolean }; // posted weeks are frozen: edits only shape weeks that aren't posted
type Draft = { slots: string; note: string }; // as stored: a different week holds only its differences (lib/slots.ts)

const NORMAL = "normal";
const WEEKS_AHEAD = 12; // how many weeks "+ Different week" offers, this one included

/** The Monday `n` weeks later. In UTC, so daylight saving can't shift the day. */
function addWeeks(monday: string, n: number): string {
  const d = new Date(`${monday}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n * 7);
  return d.toISOString().slice(0, 10);
}

/** When I'm free: the student's free hours. Their shifts are on My shifts. */
export default function MyPage() {
  return (
    <Shell role="sa">
      <div className="mx-auto max-w-md">
        <h1 className="mb-4 text-xl font-bold">When I&apos;m free</h1>
        <WhenImFree />
      </div>
    </Shell>
  );
}

function WhenImFree() {
  const toast = useToast();
  const { data, error, setData } = useApi<Free>("/api/free");
  const [tab, setTab] = useState(NORMAL);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({}); // unsaved edits, by week, so switching tabs keeps them
  const [adding, setAdding] = useState(false);
  const [busy, setBusy] = useState<"save" | "remove" | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [remind, setRemind] = useState(false); // the "your posted shifts stay the same" popup

  if (error) return <ErrorBox>{error}</ErrorBox>;
  if (!data) return <p className="text-sm text-muted">Loading…</p>;

  const saved: Record<string, Draft> = { [NORMAL]: { slots: data.normal, note: "" } };
  for (const w of data.weeks) saved[w.week] = { slots: w.slots, note: w.note ?? "" };
  const weeks = [...new Set([...Object.keys(saved), ...Object.keys(drafts)])].filter((w) => w !== NORMAL).sort();
  const choices = Array.from({ length: WEEKS_AHEAD }, (_, n) => addWeeks(data.this_week, n))
    .filter((w) => !weeks.includes(w) && !data.posted.includes(w));
  // named one by one: a week before a posted one can still be unposted (skipped), and edits do shape it
  const posted = data.posted.map((w) => weekLabel(w).replace("Wk", "week")).join(" and ");

  const normal = (drafts[NORMAL] ?? saved[NORMAL]).slots; // as shown on the Normal tab, saved or not
  const current = drafts[tab] ?? saved[tab];
  const slots = withNormal(current.slots, normal); // what the grid shows
  const missing = missingHours(slots, normal);
  const unsaved = (w: string) => !!drafts[w] && (drafts[w].slots !== saved[w]?.slots || drafts[w].note.trim() !== saved[w]?.note);

  const edit = (change: Partial<Draft>) => { setDrafts({ ...drafts, [tab]: { ...current, ...change } }); setErr(null); };
  const open = (w: string) => { setTab(w); setErr(null); };
  const addWeek = (w: string) => { // starts the same as the normal week; nothing is stored until Save
    setDrafts({ ...drafts, [w]: { slots: SAME, note: "" } });
    setAdding(false);
    open(w);
  };
  const dropDraft = (w: string, sent: Draft | undefined) => // keeps edits made while the request was running
    setDrafts((all) => (all[w] === sent ? Object.fromEntries(Object.entries(all).filter(([k]) => k !== w)) : all));

  const save = async () => {
    setBusy("save");
    setErr(null);
    try {
      // a different week only holds what differs from the normal week, so an unsaved normal week is saved with it
      for (const week of tab !== NORMAL && unsaved(NORMAL) ? [NORMAL, tab] : [tab]) {
        const sent = drafts[week];
        const row = await api<Week>(`/api/free/${week}`, { method: "PUT", body: week === NORMAL ? { slots: sent.slots } : sent });
        setData((d) => d && (week === NORMAL ? { ...d, normal: row.slots } : { ...d, weeks: [...d.weeks.filter((w) => w.week !== week), row] }));
        dropDraft(week, sent);
      }
      if (data.has_posted_shifts) setRemind(true);
      else toast("Saved · Ceasar will use this when he schedules");
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const remove = async () => {
    setBusy("remove");
    setErr(null);
    try {
      if (saved[tab]) await api(`/api/free/${tab}`, { method: "DELETE" }); // a week never saved only exists on this page
      setData((d) => d && { ...d, weeks: d.weeks.filter((w) => w.week !== tab) });
      dropDraft(tab, drafts[tab]);
      setTab(NORMAL);
      toast("Back to your normal week");
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <Card className="p-4">
      <p className="mb-3 text-sm text-muted">Set your normal week. Add a different week if you&apos;re sick, away or busy.
        {posted && <> Posted weeks stay the same ({posted}): changes count for every other week.</>}</p>

      <div className="mb-3 flex flex-wrap items-center gap-1.5">
        {[NORMAL, ...weeks].map((w) => (
          <button key={w} onClick={() => open(w)} disabled={!!busy} aria-pressed={w === tab}
            className={cn("h-8 rounded-lg px-3 text-xs font-bold", w === tab ? "bg-black text-white" : "bg-neutral-200 text-neutral-700")}>
            {w === NORMAL ? "Normal" : weekLabel(w)}{unsaved(w) && <span title="Not saved yet"> •<span className="sr-only"> not saved</span></span>}
          </button>
        ))}
        {choices.length > 0 && (
          <Button variant="ghost" className="h-8 px-2.5 text-xs" disabled={!!busy} aria-expanded={adding} onClick={() => setAdding(!adding)}>
            <Plus className="size-3.5" />Different week
          </Button>
        )}
      </div>

      {adding && (
        <form className="mb-3 flex gap-2" onSubmit={(e) => { e.preventDefault(); addWeek(String(new FormData(e.currentTarget).get("week"))); }}>
          <select name="week" aria-label="Which week is different" autoFocus className={inputCls}>
            {choices.map((w) => <option key={w} value={w}>{weekLabel(w)}{w === data.this_week && " (this week)"}</option>)}
          </select>
          <Button type="submit" variant="primary" className="h-10" disabled={!!busy}>Add</Button>
        </form>
      )}

      {tab !== NORMAL && (
        <div className="mb-3">
          <Field label="Note for Ceasar (optional)" placeholder="Sick, out of town…" maxLength={60} value={current.note}
            onChange={(e) => edit({ note: e.target.value })} />
        </div>
      )}

      <p className="mb-2 flex flex-wrap justify-between gap-x-3 text-sm">
        <b>{hours(slots)} h free</b>
        {tab !== NORMAL && <span className="text-muted">{missing > 0 ? `${missing} h missing from your normal week` : "Nothing missing from your normal week"}</span>}
      </p>
      <FreeGrid slots={slots} normal={normal}
        onChange={(now) => edit({ slots: tab === NORMAL ? now : weekMarks(now, normal, saved[tab]?.slots ?? SAME) })} />
      <p className="mt-3 text-xs text-muted">Tap or drag to mark when you&apos;re free (red). {missing > 0 && "Dashed = free in your normal week, not this one. "}8 AM – 5 PM, Mon – Fri.</p>

      {err && <div className="mt-3"><ErrorBox>{err}</ErrorBox></div>}
      <div className="mt-3 flex gap-2">
        {tab !== NORMAL && <Button onClick={remove} busy={busy === "remove"} disabled={!!busy}>Remove this week</Button>}
        <Button variant="primary" className="flex-1" onClick={save} busy={busy === "save"} disabled={!!busy || !unsaved(tab)}>Save</Button>
      </div>

      {remind && posted && (
        <Modal title="Saved" onClose={() => setRemind(false)}>
          <p className="text-sm text-muted">
            Your changes count for every week that isn&apos;t posted. Your shifts in the <b className="text-ink">{posted}</b> stay the same.
            If you can&apos;t make one, drop it in <b className="text-ink">My shifts</b>.
          </p>
          <div className="mt-5 flex justify-end">
            <Button variant="primary" autoFocus onClick={() => setRemind(false)}>I acknowledge</Button>
          </div>
        </Modal>
      )}
    </Card>
  );
}
