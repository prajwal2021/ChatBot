/* Atlas: the map of everything done in Claude (backend/app/atlas*.py). Types and the few words and colours every view shares. */
import { CircleCheck, CircleDashed, CircleHelp, Flag, Gavel, Sparkles, type LucideIcon } from "lucide-react";

export type ItemKind = "decision" | "task" | "question" | "highlight" | "milestone";
export type ThreadState = "active" | "blocked" | "paused" | "done";
export type LinkKind = "continues" | "related" | "depends_on" | "supersedes" | "duplicates";

export type AProject = { id: number; name: string; summary: string; left_off: string; next_steps: string[]; status: "active" | "paused" | "done";
  color: string; aliases: string[]; last_activity_at: string; created_at: string };
export type AThread = { id: number; title: string; origin: "claude_code" | "connector" | "import" | "paste"; project_id: number | null; claude_project: string;
  folder: string; summary: string; state: ThreadState; topics: string[]; status: "queued" | "reading" | "ready" | "error"; error: string;
  messages: number; chars: number; unread: number; placed_by_person: boolean; started_at: string; last_at: string; shape?: Shape | null; drift?: Drift | null };

/** How far a conversation's subject moved from where it began: 0 reads like its opening, 1 like another subject. */
export type Drift = { end: number; peak: number; peak_at: number; label: string; curve: [number, number][]; shifts: number[]; passages: number };

/** How a Claude Code session ran, from the sync hook: no words of the conversation, only its shape. */
export type Agent = { id: string; type: string; description: string; model: string; started: number | null; ms: number; worked_ms: number;
  tokens: number | null; tools: number | null; status: string; background: boolean };
export type Shape = { turns: number; first: number | null; last: number | null; worked_ms: number; created: number | null; first_uuid: string;
  models: string[]; api_ms: number | null; tool_ms: number | null; lines_added: number | null; lines_removed: number | null; agents: Agent[];
  // from newer hooks: how full the context got ([seconds from the start, tokens]), where it was summarised, and what did the work
  ctx?: [number, number][]; ctx_peak?: number; ctx_last?: number; replies?: number; tokens?: { out: number; cached: number; fresh: number } | null;
  compactions?: { at: number | null; trigger: string; pre: number | null; post: number | null }[];
  by_model?: { model: string; replies: number; out: number }[]; tools?: { name: string; n: number }[]; tool_calls?: number };

/** 698148 → "698k"; 1250000 → "1.3M". */
export function tok(n: number | null | undefined): string {
  if (!n) return "0";
  return n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1000 ? `${Math.round(n / 1000)}k` : String(n);
}
/** The context window a session ran with, as far as its fullest reply shows: 1M once it went past 200k. */
export const windowOf = (peak: number) => (peak > 200_000 ? 1_000_000 : 200_000);

/** A span of time as "2h 5m" / "45s". */
export function dur(ms: number | null | undefined): string {
  if (!ms || ms < 1000) return ms ? "<1s" : "0s";
  const s = Math.round(ms / 1000);
  if (s < 60) return `${s}s`;
  const m = Math.round(s / 60);
  if (m < 60) return `${m}m`;
  return `${Math.floor(m / 60)}h ${m % 60}m`;
}
/** A short model name: claude-opus-5-5 → Opus 5.5; gpt-4.1 → GPT-4.1. */
export function modelName(m: string): string {
  const c = /claude-([a-z]+)-(\d+)-(\d+)/.exec(m);
  if (c) return `${c[1][0].toUpperCase()}${c[1].slice(1)} ${c[2]}.${c[3]}`;
  return m.replace(/^gpt-/, "GPT-").replace(/-/g, " ");
}
export type AItem = { id: number; thread_id: number; kind: ItemKind; text: string; detail: string; quote: string; at: number | null; verified: boolean;
  status: string; note: string; by_person: boolean; created_at: string; updated_at: string };
export type ALink = { id: number; src: number; dst: number; kind: LinkKind; why: string; by_person: boolean };
export type Waiting = { id: number; title: string; chars: number; messages: number; last_at: string; claude_project: string };
export type Viewer = { id: number; name: string; options: { id: number; name: string; self?: boolean; shared?: boolean }[] };
export type Graph = { name: string; ai_on: boolean; embed_on: boolean; projects: AProject[]; threads: AThread[]; items: AItem[]; links: ALink[];
  topics: { name: string; threads: number[] }[]; waiting: Waiting[]; settings: { capture_code: boolean; skip_folders: string[] } | null;
  viewing: Viewer; read_only: boolean };
export type ThreadFull = AThread & { text: string; cut: boolean; items: AItem[] };
export type Cite = { n: number; thread_id: number; title: string; at: number | null; kind: string; snippet: string };

/** What is selected on the map, and so shown in the side panel. */
export type Pick = { type: "project"; id: number } | { type: "thread"; id: number } | { type: "loose" } | null;
/** A place in a conversation to open the reader at. */
export type Spot = { thread: number; at: number | null; quote?: string };

export const KIND: Record<ItemKind, { label: string; many: string; icon: LucideIcon; fg: string; bg: string; ring: string; hex: string }> = {
  decision: { label: "Decision", many: "Decisions", icon: Gavel, fg: "text-violet-700", bg: "bg-violet-50", ring: "border-violet-200", hex: "#7c3aed" },
  task: { label: "Task", many: "Tasks", icon: CircleDashed, fg: "text-blue-700", bg: "bg-blue-50", ring: "border-blue-200", hex: "#2563eb" },
  question: { label: "Open question", many: "Questions", icon: CircleHelp, fg: "text-amber-700", bg: "bg-amber-50", ring: "border-amber-200", hex: "#d97706" },
  highlight: { label: "Highlight", many: "Highlights", icon: Sparkles, fg: "text-cyan-700", bg: "bg-cyan-50", ring: "border-cyan-200", hex: "#0891b2" },
  milestone: { label: "Milestone", many: "Milestones", icon: Flag, fg: "text-emerald-700", bg: "bg-emerald-50", ring: "border-emerald-200", hex: "#059669" },
};
export const KINDS = Object.keys(KIND) as ItemKind[];
export const DONE_ICON = CircleCheck;

export const STATE: Record<ThreadState, { label: string; dot: string; text: string }> = {
  active: { label: "Active", dot: "#16a34a", text: "text-emerald-700" },
  blocked: { label: "Blocked", dot: "#ea580c", text: "text-orange-700" },
  paused: { label: "Paused", dot: "#a3a3a3", text: "text-neutral-500" },
  done: { label: "Done", dot: "#2563eb", text: "text-blue-700" },
};

export const LINK: Record<LinkKind, { label: string; back: string; color: string; dash?: string }> = {
  continues: { label: "continues", back: "is continued by", color: "#4f46e5" },
  depends_on: { label: "depends on", back: "is needed by", color: "#d97706", dash: "6 4" },
  supersedes: { label: "supersedes", back: "is superseded by", color: "#dc2626", dash: "2 4" },
  related: { label: "is related to", back: "is related to", color: "#94a3b8" },
  duplicates: { label: "duplicates", back: "duplicates", color: "#94a3b8", dash: "3 3" },
};

export const ORIGIN: Record<AThread["origin"], string> = { claude_code: "Claude Code", connector: "Claude", import: "claude.ai export", paste: "Pasted" };
export const LOOSE_COLOR = "#a3a3a3";

/** Is this item still something to act on or go by? */
export const live = (i: AItem) => i.status === "open" || i.status === "active" || i.status === "";

export function counts(items: AItem[]) {
  const c = { decision: 0, task: 0, question: 0, highlight: 0, milestone: 0, openTasks: 0, openQuestions: 0 };
  for (const i of items) {
    c[i.kind] += 1;
    if (i.kind === "task" && i.status === "open") c.openTasks += 1;
    if (i.kind === "question" && i.status === "open") c.openQuestions += 1;
  }
  return c;
}

export const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric", year: new Date(iso).getFullYear() === new Date().getFullYear() ? undefined : "numeric" });

/** The prompt that makes a new Claude chat carry on from a conversation in Atlas. */
export const continuePrompt = (t: { id: number; title: string }) =>
  `Open thread ${t.id} (“${t.title}”) from my Atlas with atlas_thread and carry on from where it stopped. Keep what we say with atlas_save (thread ${t.id}).`;
