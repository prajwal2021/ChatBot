"use client";
import { Fragment, useRef, type MouseEvent, type PointerEvent } from "react";
import { isMissing, markBox, PER_DAY } from "@/lib/slots";
import { cn } from "@/lib/utils";

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri"];
const ROWS = Array.from({ length: PER_DAY }, (_, n) => n);
const hour = (n: number) => ((8 + Math.floor(n / 2) + 11) % 12) + 1; // row 0 = 8 AM, row 10 = 1 PM
const ampm = (n: number) => (n < 8 ? "AM" : "PM");

/** The slot drawn at this spot on the screen, or null when it isn't on a slot. */
export function slotAt(e: { clientX: number; clientY: number }): number | null {
  const i = document.elementFromPoint(e.clientX, e.clientY)?.closest<HTMLElement>("[data-i]")?.dataset.i;
  return i === undefined ? null : Number(i);
}

/** The week as half-hour slots: red = free, gray = busy. Tap one, or drag to mark a whole box.
 *  Slots free in `normal` but not here get a dashed outline, so the student sees what they took away. */
export function FreeGrid({ slots, normal, onChange }: { slots: string; normal: string; onChange: (slots: string) => void }) {
  // where the drag began and the week as it was then, so shrinking the box puts slots back
  const drag = useRef<{ from: number; before: string } | null>(null);

  const start = (e: PointerEvent<HTMLDivElement>) => {
    const i = slotAt(e);
    if (i === null || e.button !== 0 || !e.isPrimary) return; // left click, pen or first finger only
    e.currentTarget.setPointerCapture(e.pointerId); // keep getting moves, and the release, outside the grid too
    drag.current = { from: i, before: slots };
    onChange(markBox(slots, i, i));
  };
  const move = (e: PointerEvent<HTMLDivElement>) => {
    if (!drag.current || !e.isPrimary) return;
    const i = slotAt(e);
    if (i !== null) onChange(markBox(drag.current.before, drag.current.from, i));
  };
  const stop = (e: PointerEvent<HTMLDivElement>) => { if (e.isPrimary) drag.current = null; };
  // Enter, Space and screen readers click without a pointer (detail 0); real clicks were handled in start()
  const keyClick = (e: MouseEvent<HTMLDivElement>) => {
    const i = (e.target as HTMLElement).dataset.i;
    if (e.detail === 0 && i !== undefined) onChange(markBox(slots, Number(i), Number(i)));
  };

  return (
    <div role="group" aria-label="Hours you're free" onPointerDown={start} onPointerMove={move} onPointerUp={stop} onPointerCancel={stop} onClick={keyClick}
      className="grid select-none grid-cols-[3rem_repeat(5,minmax(0,1fr))] gap-x-1 gap-y-0.5">
      <span />
      {DAYS.map((d) => <span key={d} className="pb-1 text-center text-xs font-semibold text-muted">{d}</span>)}
      {ROWS.map((n) => (
        <Fragment key={n}>
          <span className={cn("text-right text-[11px] leading-6 text-muted", n % 2 === 0 && "mt-1")}>
            {n % 2 === 0 && `${hour(n)} ${ampm(n)}`}
          </span>
          {DAYS.map((d, day) => {
            const i = day * PER_DAY + n;
            const free = slots[i] === "1";
            const missing = isMissing(slots, normal, i);
            return (
              // touch-none: a finger on a slot draws instead of scrolling the page
              <button key={d} type="button" data-i={i} aria-pressed={free} aria-label={`${d} ${hour(n)}:${n % 2 ? "30" : "00"} ${ampm(n)}${missing ? ", free in your normal week" : ""}`}
                className={cn("h-6 touch-none rounded focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-black",
                  n % 2 === 0 && "mt-1", free ? "bg-brand" : missing ? "border-[1.5px] border-dashed border-brand bg-brand-soft" : "bg-neutral-200")} />
            );
          })}
        </Fragment>
      ))}
    </div>
  );
}
