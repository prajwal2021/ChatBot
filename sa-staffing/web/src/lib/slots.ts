/** A week of free time is 90 characters, "1" = free: half hours from 8 AM to 5 PM, 18 a day, Monday first. */
export const PER_DAY = 18;

/** Total free hours in a week. */
export const hours = (slots: string) => [...slots].filter((s) => s === "1").length / 2;

/** Free in the normal week, but not in this one. */
export const isMissing = (slots: string, normal: string, i: number) => normal[i] === "1" && slots[i] === "0";
export const missingHours = (slots: string, normal: string) => [...slots].filter((_, i) => isMissing(slots, normal, i)).length / 2;

/** Mark the box of slots between two corners. The first corner decides: starting on a busy slot marks free, and the reverse. */
export function markBox(slots: string, from: number, to: number): string {
  const value = slots[from] === "1" ? "0" : "1";
  const [day1, day2] = [Math.floor(from / PER_DAY), Math.floor(to / PER_DAY)].sort((a, b) => a - b);
  const [n1, n2] = [from % PER_DAY, to % PER_DAY].sort((a, b) => a - b);
  return [...slots].map((old, i) => {
    const day = Math.floor(i / PER_DAY), n = i % PER_DAY;
    return day >= day1 && day <= day2 && n >= n1 && n <= n2 ? value : old;
  }).join("");
}

// A different week stores only its differences from the normal week: "1" free, "0" not free, "-" same as normal.
// So when the normal week changes, every different week is right without being touched.
export const SAME = "-".repeat(PER_DAY * 5);

/** A different week as the student sees it: the normal week with the differences on top. */
export const withNormal = (marks: string, normal: string) => [...marks].map((m, i) => (m === "-" ? normal[i] : m)).join("");

/** The differences to store when the student wants the week to look like `slots`. Slots that look as they did in `before` keep their mark. */
export function weekMarks(slots: string, normal: string, before: string): string {
  if (!slots.includes("1") && normal.includes("1")) return slots; // cleared, like out of town: hours added to normal later don't count
  const old = withNormal(before, normal);
  return [...slots].map((s, i) => (s === old[i] ? before[i] : s === normal[i] ? "-" : s)).join("");
}

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri"];

/** Half hour n of a day (0 = 8:00, 18 = 5:00, the end of the day) → "8:00", 12-hour time. */
export function clock(n: number): string {
  const h = 8 + Math.floor(n / 2);
  return `${h > 12 ? h - 12 : h}:${n % 2 ? "30" : "00"}`;
}

/** Slot 0 → "Mon 8:00", slot 19 → "Tue 8:30". */
export const slotLabel = (i: number) => `${DAYS[Math.floor(i / PER_DAY)]} ${clock(i % PER_DAY)}`;

/** A stretch of slots on one day, start to end: (2, 7) → "9:00–12:00". */
export const times = (first: number, last: number) => `${clock(first % PER_DAY)}–${clock((last % PER_DAY) + 1)}`;

/** Slots in any order → [first, last] stretches, sorted. A stretch never crosses into the next day: [16, 17, 18] → [[16, 17], [18, 18]]. */
export function stretches(on: Iterable<number>): [number, number][] {
  const out: [number, number][] = [];
  for (const i of [...on].sort((a, b) => a - b)) {
    const last = out[out.length - 1];
    if (last && i === last[1] + 1 && i % PER_DAY !== 0) last[1] = i;
    else out.push([i, i]);
  }
  return out;
}

/** When student `id` is on shift but not free, as stretches. `slots` = who is on each half hour. */
export const notFree = (slots: number[][], id: number, free: string) =>
  stretches(slots.flatMap((people, i) => (people.includes(id) && free[i] !== "1" ? [i] : [])));

/** Student `id` during a block of half hours: the ones they're `on`, and the ones "+" would `add`: the rest they're free for,
 *  or all the rest if they're free for none of it (`ask` first). */
export function blockFor(slots: number[][], block: number[], id: number, free: string) {
  const on = block.filter((i) => slots[i].includes(id)), rest = block.filter((i) => !on.includes(i));
  const can = rest.filter((i) => free[i] === "1");
  return { on, add: can.length ? can : rest, ask: rest.length > 0 && can.length === 0 };
}

/** How a week's slot compares to the normal week: free in both, free only this week (extra), free only normally (lost), or neither. */
export type Mark = "free" | "extra" | "lost" | null;
export const compareToNormal = (slots: string, normal: string): Mark[] =>
  [...slots].map((c, i) => (c === "1" ? (normal[i] === "1" ? "free" : "extra") : normal[i] === "1" ? "lost" : null));

export type Now ={ date: string; minutes: number }; // a moment in Texas: "2026-12-16" and minutes since midnight

/** The moment `d` in Texas, whatever the browser's time zone. */
export function centralNow(d = new Date()): Now {
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", { timeZone: "America/Chicago", year: "numeric", month: "2-digit",
    day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).formatToParts(d).map((x) => [x.type, x.value]));
  return { date: `${p.year}-${p.month}-${p.day}`, minutes: +p.hour * 60 + +p.minute };
}

/** Half hours gone on `day` (0 = Mon) of `week` at `now`: -1 before 8:00, 18 after 5:00. Slot n of that day has started when this is >= n. */
export function elapsed(week: string, day: number, now: Now): number {
  const d = new Date(`${week}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + day);
  const date = d.toISOString().slice(0, 10);
  if (date !== now.date) return date < now.date ? PER_DAY : -1;
  return Math.min(PER_DAY, Math.max(-1, (now.minutes - 8 * 60) / 30));
}
