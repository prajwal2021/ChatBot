"use client";
/* Sessions: your Claude work the way Claude itself is laid out — a conversation, and under it the agents it started as
   their own threads, with how long each ran. It reads the "shape" the sync hook records for every Claude Code session
   (turns, minutes worked, models, lines changed, and each agent); conversations from the connector or an import have no
   shape, so they show what is known (messages, time span) without a tree. No words of a conversation are here: the
   Reader and the panel hold those. */
import { Bot, ChevronRight, Clock, Cpu, GitBranch, Loader2, MessageSquare, Terminal, Zap } from "lucide-react";
import { useMemo, useState } from "react";
import { cn } from "@/lib/utils";
import { ORIGIN, STATE, dur, modelName, day, type Agent, type Graph, type AThread, type Pick, type Spot } from "@/lib/atlas";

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
  return (
    <div className={cn("rounded-xl border bg-white shadow-[0_1px_2px_rgba(0,0,0,.04)]", open ? "border-neutral-300" : "border-line")}>
      <div className="flex items-start gap-2.5 p-3.5">
        <button type="button" onClick={onToggle} disabled={!agents.length} aria-label={open ? "Hide the agents" : "Show the agents"}
          className={cn("mt-0.5 grid size-5 shrink-0 place-items-center rounded-md text-neutral-400", agents.length ? "hover:bg-neutral-100 hover:text-ink" : "opacity-0")}>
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
          </span>
          {!!sh?.models.length && (
            <span className="mt-1.5 flex flex-wrap items-center gap-1">
              {sh.models.map((m) => <span key={m} className="flex items-center gap-1 rounded-md bg-neutral-100 px-1.5 py-0.5 text-[10.5px] font-medium text-neutral-600"><Cpu className="size-2.5" />{modelName(m)}</span>)}
            </span>
          )}
        </button>
        <div className="shrink-0 text-right">
          <p className="text-[11.5px] text-neutral-500">{day(t.last_at)}</p>
          {running > 0 && <p className="mt-1 flex items-center justify-end gap-1 text-[11px] font-medium text-neutral-500"><Loader2 className="size-3 animate-spin" />{running} running</p>}
          {t.status === "reading" || t.status === "queued" ? <p className="mt-1 flex items-center justify-end gap-1 text-[11px] text-neutral-500"><Loader2 className="size-3 animate-spin" />reading</p> : null}
        </div>
      </div>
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
            <p className="text-[12.5px] text-neutral-500">Each conversation, and the agents it started under it. From Claude Code; how it ran, not what was said.</p>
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
