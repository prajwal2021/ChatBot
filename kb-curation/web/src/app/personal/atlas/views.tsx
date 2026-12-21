"use client";
/* Two other ways to look at the same memory: the Ledger (every decision, task, question, highlight and milestone in one
   list) and the Timeline (what you worked on when, one lane per project). */
import { ArrowUpRight } from "lucide-react";
import { useMemo, useState } from "react";
import { cn, plural } from "@/lib/utils";
import { KIND, KINDS, LOOSE_COLOR, STATE, day, live, type AThread, type Graph, type ItemKind, type Pick, type Spot } from "@/lib/atlas";
import { ItemRow } from "./panel";

type Common = { g: Graph; onPick: (p: Pick) => void; onSpot: (s: Spot) => void; reload: () => void };

export function Ledger({ g, onPick, onSpot, reload, kind, setKind }: Common & { kind: ItemKind | "all"; setKind: (k: ItemKind | "all") => void }) {
  const [openOnly, setOpenOnly] = useState(true);
  const [project, setProject] = useState<number | "all">("all");
  const threads = useMemo(() => new Map(g.threads.map((t) => [t.id, t])), [g.threads]);
  const base = g.items.filter((i) => (!openOnly || live(i)) && (project === "all" || (threads.get(i.thread_id)?.project_id ?? 0) === project));
  const rows = base.filter((i) => kind === "all" || i.kind === kind);
  const groups = [...g.projects.map((p) => ({ id: p.id, name: p.name, color: p.color })), { id: 0, name: "Not in a project yet", color: LOOSE_COLOR }]
    .map((p) => ({ ...p, rows: rows.filter((i) => (threads.get(i.thread_id)?.project_id ?? 0) === p.id) })).filter((p) => p.rows.length);
  const chip = (k: ItemKind | "all", label: string, n: number) => (
    <button key={k} type="button" onClick={() => setKind(k)} aria-pressed={kind === k}
      className={cn("flex items-center gap-1.5 rounded-full border px-3 py-1 text-[12.5px] font-medium transition-colors", kind === k ? "border-ink bg-ink text-white" : "border-line bg-white text-neutral-600 hover:border-neutral-300")}>
      {k !== "all" && (() => { const I = KIND[k].icon; return <I className={cn("size-3.5", kind === k ? "text-white" : KIND[k].fg)} />; })()}
      {label}<span className={cn("tabular-nums", kind === k ? "text-neutral-300" : "text-neutral-400")}>{n}</span>
    </button>
  );
  return (
    <div className="scroll-thin h-full overflow-y-auto bg-[#fbfbfa]">
      <div className="mx-auto max-w-4xl px-5 py-6">
        <div className="flex flex-wrap items-center gap-2">
          {chip("all", "Everything", base.length)}
          {KINDS.map((k) => chip(k, KIND[k].many, base.filter((i) => i.kind === k).length))}
          <span className="ml-auto flex items-center gap-2">
            <select value={project} onChange={(e) => setProject(e.target.value === "all" ? "all" : Number(e.target.value))} aria-label="Project" className="h-8 max-w-[200px] rounded-lg border border-line bg-white px-2 text-[12.5px]">
              <option value="all">All projects</option>
              {g.projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
            <label className="flex cursor-pointer items-center gap-1.5 text-[12.5px] text-neutral-600"><input type="checkbox" checked={openOnly} onChange={(e) => setOpenOnly(e.target.checked)} className="accent-black" /> Only what still stands or is open</label>
          </span>
        </div>
        {!groups.length && <p className="mt-16 text-center text-sm text-muted">Nothing here yet. Decisions, tasks and questions show up as your conversations are read.</p>}
        {groups.map((p) => (
          <section key={p.id} className="mt-6">
            <button type="button" onClick={() => onPick(p.id ? { type: "project", id: p.id } : { type: "loose" })} className="mb-2 flex items-center gap-2 text-left hover:underline">
              <span className="size-2.5 rounded-full" style={{ background: p.color }} /><h3 className="text-[14px] font-semibold tracking-tight">{p.name}</h3>
              <span className="text-[12px] text-neutral-400">{p.rows.length}</span>
            </button>
            <div className="divide-y divide-line rounded-2xl border border-line bg-white px-4">
              {p.rows.map((i) => (
                <div key={i.id} className="flex items-start gap-2">
                  <div className="min-w-0 flex-1"><ItemRow i={i} onSpot={onSpot} reload={reload} thread={threads.get(i.thread_id)?.title} /></div>
                  <button type="button" onClick={() => onPick({ type: "thread", id: i.thread_id })} title="Open its conversation in the panel" aria-label="Open its conversation"
                    className="mt-2 grid size-6 shrink-0 place-items-center rounded-md text-neutral-400 hover:bg-neutral-100 hover:text-ink"><ArrowUpRight className="size-3.5" /></button>
                </div>
              ))}
            </div>
          </section>
        ))}
      </div>
    </div>
  );
}

const DAY = 86400000;

export function Timeline({ g, onPick, pick }: Common & { pick: Pick }) {
  const [now] = useState(() => Date.now());
  const model = useMemo(() => {
    const ts = g.threads;
    if (!ts.length) return null;
    const floor = (iso: string) => { const d = new Date(iso); return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime(); };
    const start = Math.min(...ts.map((t) => floor(t.started_at))) - DAY, end = floor(new Date(now).toISOString()) + 2 * DAY;
    const days = Math.round((end - start) / DAY);
    const px = days <= 21 ? 44 : days <= 60 ? 22 : days <= 180 ? 9 : 4;
    const x = (iso: string | number) => ((typeof iso === "number" ? iso : new Date(iso).getTime()) - start) / DAY * px;
    const lanes = [...g.projects.map((p) => ({ id: p.id, name: p.name, color: p.color })), { id: 0, name: "Not in a project yet", color: LOOSE_COLOR }]
      .map((p) => {
        const mine = ts.filter((t) => (t.project_id ?? 0) === p.id).sort((a, b) => +new Date(a.started_at) - +new Date(b.started_at));
        const rows: number[] = [];                              // where each row's last bar ends
        const bars = mine.map((t) => {
          const a = x(t.started_at), b = Math.max(x(t.last_at), a + 14);
          let r = rows.findIndex((e) => e + 6 <= a);
          if (r < 0) { r = rows.length; rows.push(0); }
          rows[r] = b;
          return { t, a, w: b - a, r };
        });
        return { ...p, bars, h: Math.max(rows.length, 1) * 24 + 16 };
      }).filter((l) => l.bars.length);
    const ticks: { x: number; label: string; major: boolean }[] = [];
    for (let d = start; d <= end; d += DAY) {
      const dt = new Date(d), first = dt.getDate() === 1, monday = dt.getDay() === 1;
      if (px >= 22 ? true : px >= 9 ? monday || first : first) ticks.push({ x: x(d), major: first || (px >= 22 && monday),
        label: first || px < 22 ? dt.toLocaleDateString(undefined, { month: "short", day: px >= 9 ? "numeric" : undefined }) : String(dt.getDate()) });
    }
    return { lanes, w: Math.max(days * px, 600), ticks, today: x(now) };
  }, [g, now]);
  const byDay = useMemo(() => {
    const out: [string, AThread[]][] = [];
    for (const t of g.threads) { const k = new Date(t.last_at).toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" }); const grp = out.find(([d]) => d === k); if (grp) grp[1].push(t); else out.push([k, [t]]); }
    return out;
  }, [g.threads]);
  const colors = new Map(g.projects.map((p) => [p.id, p]));
  const open = pick?.type === "thread" ? pick.id : null;
  if (!model) return <p className="mt-24 text-center text-sm text-muted">No conversations yet.</p>;
  return (
    <div className="scroll-thin h-full overflow-y-auto bg-[#fbfbfa]">
      <div className="mx-auto max-w-6xl px-5 py-6">
        <div className="overflow-hidden rounded-2xl border border-line bg-white">
          <div className="flex">
            <div className="w-44 shrink-0 border-r border-line">
              <div className="h-8 border-b border-line" />
              {model.lanes.map((l) => (
                <button key={l.id} type="button" onClick={() => onPick(l.id ? { type: "project", id: l.id } : { type: "loose" })} style={{ height: l.h }} className="flex w-full items-center gap-2 border-b border-line px-3 text-left last:border-b-0 hover:bg-neutral-50">
                  <span className="size-2.5 shrink-0 rounded-full" style={{ background: l.color }} /><span className="truncate text-[12.5px] font-medium">{l.name}</span>
                </button>
              ))}
            </div>
            <div className="scroll-thin min-w-0 flex-1 overflow-x-auto" ref={(el) => { if (el && !el.dataset.done) { el.dataset.done = "1"; el.scrollLeft = el.scrollWidth; } }}>
              <div className="relative" style={{ width: model.w, minWidth: "100%" }}>
                <div className="relative h-8 border-b border-line">
                  {model.ticks.map((t) => <span key={t.x} className={cn("absolute top-2 -translate-x-1/2 whitespace-nowrap text-[10.5px]", t.major ? "font-medium text-neutral-600" : "text-neutral-400")} style={{ left: t.x }}>{t.label}</span>)}
                </div>
                {model.ticks.filter((t) => t.major).map((t) => <span key={t.x} className="absolute bottom-0 top-8 w-px bg-neutral-100" style={{ left: t.x }} />)}
                <span className="absolute bottom-0 top-8 z-10 w-px bg-brand/60" style={{ left: model.today }} title="Now" />
                {model.lanes.map((l) => (
                  <div key={l.id} className="relative border-b border-line last:border-b-0" style={{ height: l.h }}>
                    {l.bars.map((b) => (
                      <button key={b.t.id} type="button" onClick={() => onPick({ type: "thread", id: b.t.id })} title={`${b.t.title} · ${day(b.t.started_at)}${day(b.t.started_at) !== day(b.t.last_at) ? ` to ${day(b.t.last_at)}` : ""}`}
                        className={cn("absolute flex h-[18px] items-center overflow-hidden rounded-full px-1.5 text-[10.5px] font-medium text-white transition-shadow hover:shadow-md", open === b.t.id && "ring-2 ring-ink ring-offset-1")}
                        style={{ left: b.a, width: b.w, top: 8 + b.r * 24, background: l.color, opacity: b.t.state === "done" ? 0.55 : 1 }}>
                        {b.w > 70 && <span className="truncate">{b.t.title}</span>}
                      </button>
                    ))}
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
        <div className="mx-auto mt-8 max-w-3xl">
          {byDay.map(([d, ts]) => (
            <section key={d} className="relative border-l border-neutral-200 pb-6 pl-6">
              <span className="absolute -left-[5px] top-1 size-2.5 rounded-full border-2 border-white bg-neutral-400" />
              <h3 className="text-[12px] font-semibold uppercase tracking-wider text-neutral-500">{d}</h3>
              <div className="mt-2 space-y-2">
                {ts.map((t) => {
                  const p = t.project_id ? colors.get(t.project_id) : null;
                  const n = g.items.filter((i) => i.thread_id === t.id);
                  return (
                    <button key={t.id} type="button" onClick={() => onPick({ type: "thread", id: t.id })} className={cn("block w-full rounded-2xl border bg-white p-3.5 text-left transition-shadow hover:shadow-[0_6px_18px_-10px_rgba(0,0,0,.25)]", open === t.id ? "border-ink ring-1 ring-ink" : "border-line")}>
                      <span className="flex items-center gap-2 text-[11.5px] text-neutral-500">
                        <span className="size-2 rounded-full" style={{ background: p?.color || LOOSE_COLOR }} />{p?.name ?? "Not in a project yet"}
                        <span className={cn("ml-auto font-medium", STATE[t.state].text)}>{STATE[t.state].label}</span>
                      </span>
                      <span className="mt-1 block text-[14px] font-medium tracking-tight text-ink">{t.title}</span>
                      {t.summary && <span className="mt-1 line-clamp-2 block text-[12.5px] leading-snug text-neutral-600">{t.summary}</span>}
                      {!!n.length && <span className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[11.5px]">
                        {KINDS.map((k) => { const c = n.filter((i) => i.kind === k).length, K = KIND[k]; return c ? <span key={k} className={cn("flex items-center gap-1", K.fg)}><K.icon className="size-3" />{plural(c, K.label.toLowerCase())}</span> : null; })}
                      </span>}
                    </button>
                  );
                })}
              </div>
            </section>
          ))}
        </div>
      </div>
    </div>
  );
}
