import assert from "node:assert/strict";
import test from "node:test";
import { blockFor, clock, compareToNormal, hours, markBox, missingHours, notFree, SAME, slotLabel, stretches, times, centralNow, elapsed, weekMarks, withNormal } from "./slots.ts";

const BUSY = "0".repeat(90);
const on = (s) => [...s].flatMap((c, i) => (c === "1" ? [i] : []));

test("one slot switches on, then off again", () => {
  const one = markBox(BUSY, 0, 0);
  assert.deepEqual(on(one), [0]);
  assert.equal(markBox(one, 0, 0), BUSY);
});

test("a drag marks the whole box between its two corners, in any direction", () => {
  const box = [1, 2, 3, 19, 20, 21]; // Mon and Tue, 8:30 to 10:00
  for (const [from, to] of [[1, 21], [21, 1], [3, 19], [19, 3]]) assert.deepEqual(on(markBox(BUSY, from, to)), box);
});

test("starting on a free slot clears the box, and nothing outside it", () => {
  const out = markBox("1".repeat(90), 89, 70); // Fri 4:30 back to Thu 4:00
  assert.deepEqual([...out].flatMap((c, i) => (c === "0" ? [i] : [])), [70, 71, 88, 89]);
  assert.equal(out.length, 90);
});

test("hours counts half an hour per free slot", () => {
  assert.equal(hours(BUSY), 0);
  assert.equal(hours(markBox(BUSY, 0, 2)), 1.5);
  assert.equal(hours("1".repeat(90)), 45);
});

test("missing hours are only those free in the normal week and busy now", () => {
  const normal = markBox(BUSY, 0, 5); // Mon 8:00 to 11:00
  assert.equal(missingHours(normal, normal), 0);
  assert.equal(missingHours(markBox(normal, 0, 2), normal), 1.5);
  assert.equal(missingHours(markBox(BUSY, 18, 23), normal), 3); // moved to Tuesday: extra hours don't cancel missing ones
});

test("a different week is the normal week with its own differences on top", () => {
  const before = markBox(BUSY, 0, 7), after = markBox(BUSY, 4, 11); // Mon 8-12, then Mon 10-2
  const marks = weekMarks(markBox(markBox(before, 6, 6), 18, 18), before, SAME); // not free Mon 11:00, free Tue 8:00
  assert.deepEqual([...marks].flatMap((m, i) => (m === "-" ? [] : [[i, m]])), [[6, "0"], [18, "1"]]);
  assert.equal(withNormal(marks, after), markBox(markBox(after, 6, 6), 18, 18));
});

test("undoing a change leaves no difference, even after a drag that cleared everything", () => {
  const normal = markBox(BUSY, 0, 7);
  const cleared = weekMarks(BUSY, normal, SAME);
  assert.equal(cleared, BUSY); // out of town: hours added to the normal week later don't count that week
  assert.equal(withNormal(cleared, "1".repeat(90)), BUSY);
  assert.equal(weekMarks(normal, normal, SAME), SAME);
});

test("an hour taken off and saved stays off when the normal week drops it and adds it back", () => {
  const normal = markBox(BUSY, 0, 7), without6 = markBox(normal, 6, 6);
  const marks = weekMarks(without6, normal, SAME);
  const edited = weekMarks(markBox(without6, 20, 20), without6, marks); // another edit while the normal week lacks it too
  assert.equal(withNormal(edited, normal), markBox(without6, 20, 20));
});

test("an empty copy of an empty normal week fills in with it", () => {
  assert.equal(withNormal(weekMarks(BUSY, BUSY, SAME), markBox(BUSY, 0, 7)), markBox(BUSY, 0, 7));
});

test("slot labels: day, 12-hour time, half hours", () => {
  assert.deepEqual([0, 1, 9, 17, 19, 89].map(slotLabel), ["Mon 8:00", "Mon 8:30", "Mon 12:30", "Mon 4:30", "Tue 8:30", "Fri 4:30"]);
});

test("clock: start of each half hour in a day, up to 5:00", () => {
  assert.deepEqual([0, 1, 8, 9, 17, 18].map(clock), ["8:00", "8:30", "12:00", "12:30", "4:30", "5:00"]);
});

test("times: a stretch's start and end without the day", () => {
  assert.equal(times(18 + 10, 18 + 10), "1:00–1:30");
});

test("centralNow: the date and minutes since midnight in Texas", () => {
  assert.deepEqual(centralNow(new Date("2026-12-16T19:15:00Z")), { date: "2026-12-16", minutes: 13 * 60 + 15 }); // CST
  assert.deepEqual(centralNow(new Date("2026-12-17T03:00:00Z")), { date: "2026-12-16", minutes: 21 * 60 }); // still Wednesday there
  assert.deepEqual(centralNow(new Date("2026-07-01T17:00:00Z")), { date: "2026-07-01", minutes: 12 * 60 }); // CDT
});

test("elapsed: half hours gone on a day, -1 before it starts, 18 once it's over", () => {
  const wed115 = { date: "2026-12-16", minutes: 13 * 60 + 15 };
  assert.deepEqual([0, 1, 2, 3, 4].map((d) => elapsed("2026-12-14", d, wed115)), [18, 18, 10.5, -1, -1]);
  assert.equal(elapsed("2026-12-14", 2, { date: "2026-12-16", minutes: 3 * 60 }), -1); // before 8 AM
  assert.equal(elapsed("2026-12-14", 2, { date: "2026-12-16", minutes: 20 * 60 }), 18); // after 5 PM
  assert.equal(elapsed("2026-12-21", 0, wed115), -1); // next week
});

test("stretches merge neighbours and split at gaps", () => {
  assert.deepEqual(stretches([3, 1, 2, 6]), [[1, 3], [6, 6]]);
  assert.deepEqual(stretches([]), []);
});

test("a stretch never runs from one day into the next", () => {
  assert.deepEqual(stretches([16, 17, 18, 19]), [[16, 17], [18, 19]]); // Mon 4:00–5:00, Tue 8:00–9:00
});

test("compareToNormal marks each slot against the normal week", () => {
  assert.deepEqual(compareToNormal("1100", "1010"), ["free", "extra", "lost", null]);
});

test("notFree: the times a student is on shift but not free, and nothing for anyone else", () => {
  const slots = Array.from({ length: 90 }, (_, i) => (i < 4 ? [7, 8] : i === 18 ? [7] : [])); // both Mon 8:00 to 10:00, 7 also Tue 8:00
  assert.deepEqual(notFree(slots, 7, markBox(BUSY, 0, 1)), [[2, 3], [18, 18]]); // 7 is free Mon 8:00 to 9:00 only
  assert.deepEqual(notFree(slots, 8, markBox(BUSY, 0, 3)), []); // free for the whole shift
  assert.deepEqual(notFree(slots, 9, BUSY), []); // not on shift
});

// Mon 9:00-11:00 is slots 2-5. Student 1 is on 2 and 3.
const BLOCK = [2, 3, 4, 5];
const SLOTS = Array.from({ length: 90 }, (_, i) => (i === 2 || i === 3 ? [1, 9] : [9]));
const freeAt = (...is) => [...BUSY].map((_, i) => (is.includes(i) ? "1" : "0")).join("");

test("a block: on all of it, nothing left to add", () => {
  assert.deepEqual(blockFor(SLOTS, BLOCK, 9, BUSY), { on: BLOCK, add: [], ask: false });
});

test("a block: on for part, adding fills only the free rest, or all the rest after asking", () => {
  assert.deepEqual(blockFor(SLOTS, BLOCK, 1, freeAt(2, 3, 4)), { on: [2, 3], add: [4], ask: false });
  assert.deepEqual(blockFor(SLOTS, BLOCK, 1, freeAt(2, 3)), { on: [2, 3], add: [4, 5], ask: true });
});

test("a block: free for all, for part, or not at all", () => {
  assert.deepEqual(blockFor(SLOTS, BLOCK, 7, "1".repeat(90)), { on: [], add: BLOCK, ask: false });
  assert.deepEqual(blockFor(SLOTS, BLOCK, 7, freeAt(1, 2, 5, 6)), { on: [], add: [2, 5], ask: false });
  assert.deepEqual(blockFor(SLOTS, BLOCK, 7, freeAt(1, 6)), { on: [], add: BLOCK, ask: true });
});
