"use client";
/* Sessions: your Claude work the way Claude itself is laid out — a conversation, and under it the agents it started as
   their own threads, with how long each ran. It reads the "shape" the sync hook records for every Claude Code session
   (turns, minutes worked, models, lines changed, and each agent); conversations from the connector or an import have no
   shape, so they show what is known (messages, time span) without a tree. No words of a conversation are here: the
   Reader and the panel hold those. */
import { Bot, ChevronRight, Clock, Cpu, Gauge, GitBranch, Loader2, MessageSquare, Route, Scissors, Terminal, Wrench, Zap } from "lucide-react";
import { useMemo, useState } from "react";
import { cn } from "@/lib/utils";
import { ORIGIN, STATE, dur, modelName, day, tok, windowOf, type Agent, type Drift, type Graph, type AThread, type Pick, type Shape, type Spot } from "@/lib/atlas";

const AGENT_TINT: Record<string, string> = {
  Explore: "bg-sky-100 text-sky-700", Plan: "bg-violet-100 text-violet-700", "web-fetch": "bg-emerald-100 text-emerald-700",
  general: "bg-amber-100 text-amber-700", fork: "bg-rose-100 text-rose-700",
};
const tintFor = (t: string) => AGENT_TINT[t] ?? AGENT_TINT[t.split("-")[0]] ?? "bg-neutral-100 text-neutral-600";

function Stat({ icon: Icon, value, label }: { icon: typeof Clock; value: string; label: string }) {
  return (
    <span className="flex items-center gap-1.5 text-[12.5px] text-neutral-600" title={label}>
      <Icon className="size-3.5 text-neutral-400" /><span className="font-medium tabular-nums text-ink">{value}</span>{label}
    </span>
  );
}

/** One agent the session started, as a thread under it: what it was for, how long it ran, how much it did. */
function AgentRow({ a, floor }: { a: Agent; floor: number }) {
  const width = floor > 0 ? Math.max(3, Math.min(100, (a.ms / floor) * 100)) : 0;
  return (
    <li className="relative flex items-center gap-3 py-1.5 pl-6">
      <span className="absolute left-2 top-0 h-full w-px bg-line" aria-hidden />
      <span className="absolute left-2 top-1/2 h-px w-3 bg-line" aria-hidden />
      <span className={cn("flex shrink-0 items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] font-medium", tintFor(a.type))}>
        <Bot className="size-3" />{a.type}
      </span>
      <span className="min-w-0 flex-1 truncate text-[12.5px] text-neutral-700" title={a.description}>{a.description || "an agent"}</span>
      <span className="hidden h-1.5 w-20 overflow-hidden rounded-full bg-neutral-100 sm:block" title={`${dur(a.ms)} running`}>
        <span className="block h-full rounded-full bg-neutral-400" style={{ width: `${width}%` }} />
      </span>
      <span className="w-12 shrink-0 text-right text-[12px] font-medium tabular-nums text-neutral-700">{dur(a.ms)}</span>
      {a.status === "running" ? <Loader2 className="size-3 shrink-0 animate-spin text-neutral-400" /> : <span className="w-3 shrink-0" />}
    </li>
  );
}

const DRIFT_TONE = (d: number) => (d < 0.15 ? "text-emerald-700 bg-emerald-50" : d < 0.35 ? "text-amber-700 bg-amber-50" : d < 0.6 ? "text-orange-700 bg-orange-50" : "text-rose-700 bg-rose-50");
const toolName = (n: string) => n.replace(/^mcp__/, "").replace(/__/g, " · ").replace(/_/g, " ");

/** A small line chart: points are [x, y]; `marks` are x positions drawn as dashed verticals. */
function Spark({ points, max, marks = [], color, fill }: { points: [number, number][]; max: number; marks?: number[]; color: string; fill: string }) {
  if (points.length < 2) return <div className="grid h-[72px] place-items-center rounded-lg bg-neutral-50 text-[11.5px] text-neutral-400">Not enough to draw yet</div>;
  const W = 400, H = 72, x0 = points[0][0], x1 = points[points.length - 1][0] || 1;
  const X = (x: number) => ((x - x0) / Math.max(x1 - x0, 1e-9)) * W, Y = (y: number) => H - 3 - (Math.min(y, max) / Math.max(max, 1e-9)) * (H - 8);
  const line = points.map(([x, y], i) => `${i ? "L" : "M"}${X(x).toFixed(1)},${Y(y).toFixed(1)}`).join(" ");
  return (
    <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" className="h-[72px] w-full rounded-lg bg-neutral-50">
      <path d={`${line} L${W},${H} L0,${H} Z`} fill={fill} />
      <path d={line} fill="none" stroke={color} strokeWidth={1.6} vectorEffect="non-scaling-stroke" />
      {marks.map((m, i) => <line key={i} x1={X(m)} x2={X(m)} y1={0} y2={H} stroke="#525252" strokeWidth={1} strokeDasharray="3 3" vectorEffect="non-scaling-stroke" />)}
    </svg>
  );
}

function Block({ icon: Icon, title, note, children }: { icon: typeof Clock; title: string; note?: string; children: React.ReactNode }) {
  return (
    <div>
      <p className="mb-1.5 flex items-center gap-1.5 text-[12px] font-semibold text-neutral-700"><Icon className="size-3.5 text-neutral-400" />{title}{note && <span className="font-normal text-neutral-500">{note}</span>}</p>
      {children}
    </div>
  );
}

/** How a session ran, opened under it: which models did the work, how full the context got and where it was summarised,
 *  how far the subject drifted, and which tools it used. */
function Insights({ sh, drift }: { sh?: Shape | null; drift?: Drift | null }) {
  const models = sh?.by_model ?? [], replies = models.reduce((n, m) => n + m.replies, 0);
  const peak = sh?.ctx_peak ?? 0, win = windowOf(peak), comps = sh?.compactions ?? [];
  const t0 = sh?.first ?? 0;
  const tools = sh?.tools ?? [], most = Math.max(1, ...tools.map((x) => x.n));
  const TINT = ["bg-ink", "bg-indigo-500", "bg-sky-500", "bg-emerald-500", "bg-amber-500"];
  return (
    <div className="grid gap-x-6 gap-y-4 border-t border-line bg-white px-4 py-3.5 md:grid-cols-2">
      {!!models.length && (
        <Block icon={Cpu} title="Models" note={` ${replies} replies`}>
          <div className="flex h-2 overflow-hidden rounded-full bg-neutral-100">
            {models.map((m, i) => <span key={m.model} className={TINT[i % TINT.length]} style={{ width: `${(m.replies / Math.max(replies, 1)) * 100}%` }} title={`${modelName(m.model)}: ${m.replies} replies`} />)}
          </div>
          <ul className="mt-1.5 space-y-0.5">
            {models.map((m, i) => (
              <li key={m.model} className="flex items-center gap-2 text-[12px] text-neutral-700">
                <span className={cn("size-2 rounded-full", TINT[i % TINT.length])} /><span className="flex-1 font-medium">{modelName(m.model)}</span>
                <span className="tabular-nums text-neutral-500">{Math.round((m.replies / Math.max(replies, 1)) * 100)}% · {tok(m.out)} written</span>
              </li>
            ))}
          </ul>
        </Block>
      )}
      {!!sh?.tokens && (
        <Block icon={Zap} title="Work done">
          <ul className="grid grid-cols-2 gap-x-4 gap-y-1 text-[12px] text-neutral-700">
            <li><span className="font-semibold tabular-nums text-ink">{dur(sh.worked_ms)}</span> worked</li>
            <li><span className="font-semibold tabular-nums text-ink">{dur(sh.api_ms)}</span> waiting on the model</li>
            <li><span className="font-semibold tabular-nums text-ink">{dur(sh.tool_ms)}</span> running tools</li>
            <li><span className="font-semibold tabular-nums text-ink">{sh.tool_calls ?? 0}</span> tool calls</li>
            <li><span className="font-semibold tabular-nums text-ink">{tok(sh.tokens.out)}</span> tokens written</li>
            <li title="Read again from the cache on later replies"><span className="font-semibold tabular-nums text-ink">{tok(sh.tokens.cached)}</span> re-read from cache</li>
          </ul>
        </Block>
      )}
      {!!sh?.ctx?.length && (
        <Block icon={Gauge} title="Context" note={` peaked at ${tok(peak)} of about ${tok(win)} (${Math.round((peak / win) * 100)}%)`}>
          <Spark points={sh.ctx} max={win} marks={comps.map((c) => (c.at ?? 0) - t0).filter((x) => x > 0)} color="#4f46e5" fill="rgba(79,70,229,.10)" />
          <p className="mt-1 flex flex-wrap items-center gap-x-3 text-[11.5px] text-neutral-500">
            <span>How much Claude had in front of it at each reply.</span>
            {comps.map((c, i) => (
              <span key={i} className="flex items-center gap-1 font-medium text-neutral-700" title="The conversation was summarised to make room: earlier detail was dropped from Claude's view (Atlas still has all of it)">
                <Scissors className="size-3" /> summarised {tok(c.pre)} → {tok(c.post)}
              </span>
            ))}
            {!comps.length && <span>Never summarised.</span>}
          </p>
        </Block>
      )}
      {drift ? (
        <Block icon={Route} title="Drift" note={` ${drift.label.toLowerCase()} · ended ${Math.round(drift.end * 100)}% away, furthest ${Math.round(drift.peak * 100)}%`}>
          <Spark points={drift.curve} max={1} marks={drift.shifts} color="#ea580c" fill="rgba(234,88,12,.10)" />
          <p className="mt-1 text-[11.5px] text-neutral-500">How far the subject moved from where the conversation began, start to end.{drift.shifts.length ? ` Dashed lines: ${drift.shifts.length === 1 ? "where" : `${drift.shifts.length} places`} it changed sharply.` : ""}</p>
        </Block>
      ) : sh?.ctx?.length ? <Block icon={Route} title="Drift"><p className="text-[12px] text-neutral-500">Shown once the conversation is long enough and has been read.</p></Block> : null}
      {!!tools.length && (
        <Block icon={Wrench} title="Tools">
          <ul className="space-y-1">
            {tools.slice(0, 6).map((x) => (
              <li key={x.name} className="flex items-center gap-2 text-[12px] text-neutral-700">
                <span className="w-44 shrink-0 truncate" title={x.name}>{toolName(x.name)}</span>
                <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-neutral-100"><span className="block h-full rounded-full bg-neutral-400" style={{ width: `${(x.n / most) * 100}%` }} /></span>
                <span className="w-9 shrink-0 text-right tabular-nums text-neutral-500">{x.n}</span>
              </li>
            ))}
          </ul>
        </Block>
      )}
    </div>
  );
}

/** One conversation: its headline numbers, and the agents under it (a Claude Code session) when it has any. */
function SessionCard({ t, onPick, open, onToggle }: {
  t: AThread; onPick: (p: Pick) => void; open: boolean; onToggle: () => void;
}) {
  const sh = t.shape;
  const agents = sh?.agents ?? [];
  const floor = Math.max(1, ...agents.map((a) => a.ms));
  const agentMs = agents.reduce((s, a) => s + a.ms, 0);
  const running = agents.filter((a) => a.status === "running").length;
  const Icon = t.origin === "claude_code" ? Terminal : MessageSquare;
  const more = !!agents.length || !!sh?.ctx?.length || !!t.drift;
  const peak = sh?.ctx_peak ?? 0, comps = sh?.compactions?.length ?? 0;
  return (
    <div className={cn("rounded-xl border bg-white shadow-[0_1px_2px_rgba(0,0,0,.04)]", open ? "border-neutral-300" : "border-line")}>
      <div className="flex items-start gap-2.5 p-3.5">
        <button type="button" onClick={onToggle} disabled={!more} aria-label={open ? "Hide how it ran" : "Show how it ran"}
          className={cn("mt-0.5 grid size-5 shrink-0 place-items-center rounded-md text-neutral-400", more ? "hover:bg-neutral-100 hover:text-ink" : "opacity-0")}>
          <ChevronRight className={cn("size-4 transition-transform", open && "rotate-90")} />
        </button>
        <button type="button" onClick={() => onPick({ type: "thread", id: t.id })} className="min-w-0 flex-1 text-left">
          <span className="flex items-center gap-2">
            <span className="size-2 shrink-0 rounded-full" style={{ background: STATE[t.state].dot }} title={STATE[t.state].label} />
            <span className="truncate text-[14px] font-semibold tracking-tight text-ink hover:underline">{t.title}</span>
          </span>
          <span className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1">
            <Stat icon={Icon} value={ORIGIN[t.origin]} label="" />
            {sh ? <Stat icon={MessageSquare} value={String(sh.turns)} label={sh.turns === 1 ? "turn" : "turns"} />
              : t.messages ? <Stat icon={MessageSquare} value={String(t.messages)} label="messages" /> : null}
            {sh && sh.worked_ms > 0 && <Stat icon={Clock} value={dur(sh.worked_ms)} label="worked" />}
            {!!agents.length && <Stat icon={GitBranch} value={String(agents.length)} label={agents.length === 1 ? "agent" : "agents"} />}
            {agentMs > 0 && <Stat icon={Bot} value={dur(agentMs)} label="in agents" />}
            {!!(sh?.lines_added) && <Stat icon={Zap} value={`+${sh.lines_added}`} label="lines" />}
            {peak > 0 && <Stat icon={Gauge} value={`${Math.round((peak / windowOf(peak)) * 100)}%`} label={`context${comps ? ` · summarised ${comps === 1 ? "once" : `${comps} times`}` : ""}`} />}
          </span>
          {!!sh?.models.length && (
            <span className="mt-1.5 flex flex-wrap items-center gap-1">
              {sh.models.map((m) => <span key={m} className="flex items-center gap-1 rounded-md bg-neutral-100 px-1.5 py-0.5 text-[10.5px] font-medium text-neutral-600"><Cpu className="size-2.5" />{modelName(m)}</span>)}
              {t.drift && <span className={cn("flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[10.5px] font-medium", DRIFT_TONE(t.drift.end))} title="How far the subject moved from where the conversation began"><Route className="size-2.5" />{t.drift.label}</span>}
            </span>
          )}
          {!sh?.models.length && t.drift && (
            <span className="mt-1.5 flex"><span className={cn("flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[10.5px] font-medium", DRIFT_TONE(t.drift.end))}><Route className="size-2.5" />{t.drift.label}</span></span>
          )}
        </button>
        <div className="shrink-0 text-right">
          <p className="text-[11.5px] text-neutral-500">{day(t.last_at)}</p>
          {running > 0 && <p className="mt-1 flex items-center justify-end gap-1 text-[11px] font-medium text-neutral-500"><Loader2 className="size-3 animate-spin" />{running} running</p>}
          {t.status === "reading" || t.status === "queued" ? <p className="mt-1 flex items-center justify-end gap-1 text-[11px] text-neutral-500"><Loader2 className="size-3 animate-spin" />reading</p> : null}
        </div>
      </div>
      {open && (!!sh?.ctx?.length || !!t.drift) && <Insights sh={sh} drift={t.drift} />}
      {open && !!agents.length && (
        <ul className="border-t border-line px-3.5 pb-2.5 pt-1">
          {agents.map((a) => <AgentRow key={a.id} a={a} floor={floor} />)}
        </ul>
      )}
    </div>
  );
}

export function Sessions({ g, onPick }: { g: Graph; onPick: (p: Pick) => void; onSpot: (s: Spot) => void }) {
  const [open, setOpen] = useState<Set<number>>(new Set());
  const [only, setOnly] = useState(false);                       // only sessions that started agents
  const toggle = (id: number) => setOpen((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });

  const totals = useMemo(() => {
    let worked = 0, agentMs = 0, agents = 0, coded = 0;
    for (const t of g.threads) {
      if (!t.shape) continue;
      worked += t.shape.worked_ms;
      coded += 1;
      for (const a of t.shape.agents) { agents += 1; agentMs += a.ms; }
    }
    return { worked, agentMs, agents, coded };
  }, [g.threads]);

  // newest first; by day, like a Claude history
  const groups = useMemo(() => {
    const kept = g.threads.filter((t) => !only || (t.shape?.agents.length ?? 0) > 0)
      .slice().sort((a, b) => +new Date(b.last_at) - +new Date(a.last_at));
    const out: [string, AThread[]][] = [];
    for (const t of kept) {
      const k = new Date(t.last_at).toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" });
      const last = out[out.length - 1];
      if (last && last[0] === k) last[1].push(t); else out.push([k, [t]]);
    }
    return out;
  }, [g.threads, only]);

  return (
    <div className="h-full overflow-y-auto bg-[#fbfbfa]">
      <div className="mx-auto max-w-3xl px-5 py-6">
        <div className="mb-4 flex flex-wrap items-center gap-3">
          <div className="flex-1">
            <h2 className="text-[17px] font-semibold tracking-tight">Sessions</h2>
            <p className="text-[12.5px] text-neutral-500">Each conversation and how it ran: models, time, context, drift, and the agents it started. Open one for the detail.</p>
          </div>
          {totals.coded > 0 && (
            <div className="flex items-center gap-x-4 gap-y-1 rounded-xl border border-line bg-white px-3.5 py-2 text-[12px]">
              <span><span className="font-semibold tabular-nums text-ink">{dur(totals.worked)}</span> <span className="text-neutral-500">worked</span></span>
              <span className="h-3 w-px bg-neutral-200" />
              <span><span className="font-semibold tabular-nums text-ink">{totals.agents}</span> <span className="text-neutral-500">agents</span></span>
              <span><span className="font-semibold tabular-nums text-ink">{dur(totals.agentMs)}</span> <span className="text-neutral-500">in agents</span></span>
            </div>
          )}
        </div>
        {totals.agents > 0 && (
          <label className="mb-3 flex w-fit cursor-pointer items-center gap-2 text-[12.5px] text-neutral-600">
            <input type="checkbox" checked={only} onChange={(e) => setOnly(e.target.checked)} className="size-3.5 accent-ink" /> Only sessions that started agents
          </label>
        )}
        {!groups.length ? (
          <div className="rounded-2xl border border-dashed border-neutral-300 px-6 py-16 text-center">
            <Terminal className="mx-auto size-6 text-neutral-400" />
            <p className="mt-2 text-sm text-muted">No sessions yet. Claude Code sessions in your synced folders appear here, with the agents they run.</p>
          </div>
        ) : groups.map(([label, rows]) => (
          <section key={label} className="mb-5">
            <h3 className="mb-2 text-[12px] font-semibold uppercase tracking-wide text-neutral-400">{label}</h3>
            <div className="space-y-2">
              {rows.map((t) => <SessionCard key={t.id} t={t} onPick={onPick} open={open.has(t.id)} onToggle={() => toggle(t.id)} />)}
            </div>
          </section>
        ))}
      </div>
    </div>
  );
}
