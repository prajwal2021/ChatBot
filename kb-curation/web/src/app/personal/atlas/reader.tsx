"use client";
/* The conversation itself, whole, with the place a decision or task came from marked in it. */
import { X } from "lucide-react";
import { useEffect, useMemo, useRef } from "react";
import { useApi } from "@/lib/api";
import { cn, plural } from "@/lib/utils";
import { Loading } from "@/components/ui";
import { KIND, ORIGIN, day, live, type Spot, type ThreadFull } from "@/lib/atlas";

type Msg = { who: "Person" | "Claude"; start: number; end: number };

function messages(text: string): Msg[] {
  const out: Msg[] = [];
  const re = /(^|\n\n)(Person|Claude): /g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text))) {
    const start = m.index + m[0].length;
    if (out.length) out[out.length - 1].end = m.index;
    out.push({ who: m[2] as Msg["who"], start, end: text.length });
  }
  if (!out.length && text.trim()) out.push({ who: "Person", start: 0, end: text.length });
  return out;
}

/** Where the quote ends in the text: as many letters on from `at` as the quote has (spaces may differ). */
function quoteEnd(text: string, at: number, quote: string): number {
  let need = quote.replace(/\s+/g, "").length, i = at;
  while (i < text.length && need > 0) { if (!/\s/.test(text[i])) need -= 1; i += 1; }
  return i;
}

const TOOL = /^\[Claude used .+\]$/;

function Body({ text, from, mark }: { text: string; from: number; mark: [number, number] | null }) {
  const piece = (s: string, key: string) => s.split("\n").map((line, n, all) => (
    <span key={`${key}${n}`} className={TOOL.test(line.trim()) ? "text-[12px] text-neutral-400" : undefined}>{line}{n < all.length - 1 ? "\n" : ""}</span>
  ));
  if (!mark || mark[1] <= from || mark[0] >= from + text.length) return <>{piece(text, "a")}</>;
  const a = Math.max(mark[0] - from, 0), b = Math.min(mark[1] - from, text.length);
  return <>{piece(text.slice(0, a), "a")}<mark data-mark className="rounded-[3px] bg-amber-200/80 px-0.5 text-ink ring-2 ring-amber-200/80">{text.slice(a, b)}</mark>{piece(text.slice(b), "c")}</>;
}

export function Reader({ spot, of = "", onSpot, onClose }: { spot: Spot; of?: string; onSpot: (s: Spot) => void; onClose: () => void }) {
  const d = useApi<ThreadFull>(`/api/personal/atlas/threads/${spot.thread}${of ? `?of=${of}` : ""}`);
  const t = d.data?.id === spot.thread ? d.data : undefined;
  const scroller = useRef<HTMLDivElement>(null);
  const msgs = useMemo(() => (t ? messages(t.text) : []), [t]);
  const mark = useMemo<[number, number] | null>(() => (t && spot.at != null ? [spot.at, spot.quote ? quoteEnd(t.text, spot.at, spot.quote) : Math.min(t.text.length, spot.at + 220)] : null), [t, spot.at, spot.quote]);
  useEffect(() => {
    const h = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
  useEffect(() => {                                             // go to the marked words; with none, to the end, where the conversation stopped
    const el = scroller.current;
    if (!el || !t) return;
    const m = el.querySelector("[data-mark]");
    if (m) m.scrollIntoView({ block: "center" });
    else el.scrollTop = spot.at == null ? el.scrollHeight : 0;
  }, [t, mark, spot.at]);
  const pinned = (t?.items ?? []).filter((i) => i.at != null).sort((a, b) => (a.at ?? 0) - (b.at ?? 0));
  return (
    <div className="fixed inset-0 z-[65] flex items-stretch justify-center bg-black/35 p-3 backdrop-blur-[1px] sm:p-6" onMouseDown={onClose}>
      <div role="dialog" aria-modal="true" aria-label="Conversation" onMouseDown={(e) => e.stopPropagation()} className="rise flex w-full max-w-6xl flex-col overflow-hidden rounded-2xl border border-line bg-white shadow-2xl">
        <header className="flex items-center gap-3 border-b border-line px-5 py-3">
          <div className="min-w-0 flex-1">
            <h2 className="truncate text-[15px] font-semibold tracking-tight">{t?.title ?? "Conversation"}</h2>
            {t && <p className="text-[12px] text-neutral-500">{ORIGIN[t.origin]} · {day(t.started_at)} · {plural(t.messages, "message")} · {t.chars.toLocaleString()} characters, kept in full</p>}
          </div>
          <button type="button" onClick={onClose} aria-label="Close" className="grid size-8 place-items-center rounded-lg text-neutral-500 hover:bg-neutral-100 hover:text-ink"><X className="size-4" /></button>
        </header>
        <div className="flex min-h-0 flex-1">
          <div ref={scroller} className="scroll-thin min-w-0 flex-1 overflow-y-auto bg-[#fbfbfa] px-4 py-5 sm:px-8">
            {!t ? (d.error ? <p className="text-sm text-orange-700">{d.error}</p> : <Loading label="Opening the conversation…" />) : (
              <div className="mx-auto max-w-3xl space-y-4">
                {msgs.map((m) => (
                  <div key={m.start} className={cn("flex", m.who === "Person" ? "justify-end" : "justify-start")}>
                    <div className={cn("max-w-[88%] whitespace-pre-wrap break-words rounded-2xl px-4 py-2.5 text-[13.5px] leading-relaxed", m.who === "Person" ? "bg-[#161616] text-white [&_mark]:text-ink" : "border border-line bg-white text-neutral-800")}>
                      <p className={cn("mb-0.5 text-[10.5px] font-semibold uppercase tracking-wider", m.who === "Person" ? "text-neutral-400" : "text-neutral-400")}>{m.who === "Person" ? "You" : "Claude"}</p>
                      <Body text={t.text.slice(m.start, m.end)} from={m.start} mark={mark} />
                    </div>
                  </div>
                ))}
                {t.cut && <p className="text-center text-[12px] text-neutral-500">This conversation is longer than what is shown here; all of it is kept and searched.</p>}
              </div>
            )}
          </div>
          {!!pinned.length && (
            <aside className="scroll-thin hidden w-[300px] shrink-0 overflow-y-auto border-l border-line p-3 md:block">
              <p className="px-2 pb-1.5 text-[11px] font-semibold uppercase tracking-wider text-neutral-500">Remembered from it, in order</p>
              {pinned.map((i) => {
                const K = KIND[i.kind], on = spot.at === i.at;
                return (
                  <button key={i.id} type="button" onClick={() => onSpot({ thread: spot.thread, at: i.at, quote: i.quote })}
                    className={cn("flex w-full items-start gap-2 rounded-lg px-2 py-1.5 text-left", on ? "bg-amber-50 ring-1 ring-amber-200" : "hover:bg-neutral-100")}>
                    <span className={cn("mt-0.5 grid size-5 shrink-0 place-items-center rounded-md border", K.bg, K.ring)}><K.icon className={cn("size-3", K.fg)} /></span>
                    <span className={cn("text-[12.5px] leading-snug text-neutral-800", !live(i) && "text-neutral-400 line-through")}>{i.text}</span>
                  </button>
                );
              })}
            </aside>
          )}
        </div>
      </div>
    </div>
  );
}
