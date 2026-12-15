/* Types and helpers for Worklog and Orbit (one model of work: see planning/worklog.md and planning/orbit.md). */

export type StatusId = "todo" | "doing" | "review" | "blocked" | "done" | "dropped";
export type Category = "todo" | "doing" | "done";
export type IssueType = "epic" | "story" | "task" | "bug" | "subtask" | "idea" | "question" | "decision";
export type Role = "lead" | "admin" | "editor" | "viewer";

export type Issue = {
  id: number; key: string; project_id: number; number: number; type: IssueType; title: string; description: string;
  status: StatusId; status_label: string; category: Category; priority: number;
  assignee_id: number | null; assignee: string | null; reporter_id: number | null; reporter: string | null;
  labels: string[]; points: number | null; estimate_minutes: number | null; sprint_id: number | null; epic_id: number | null;
  parent_id: number | null; depends_on: number[]; due: string | null; rank: number; created_by: string; session_id: number | null;
  created_at: string; updated_at: string; done_at: string | null;
};

export type Sprint = {
  id: number; project_id: number; name: string; goal: string; state: "future" | "active" | "closed";
  start_date: string | null; end_date: string | null; started_at: string | null; completed_at: string | null;
  stats: { issues: number; done: number; points: number; done_points: number };
};

export type Project = {
  id: number; key: string; name: string; description: string; owner_id: number; owner: string; board: "scrum" | "kanban";
  status: "active" | "paused" | "done" | "archived"; summary: string; left_off: string; next_steps: string[]; color: string;
  role: Role | null; mine: boolean; can_edit: boolean; can_admin: boolean; last_activity_at: string; created_at: string;
  counts: Record<StatusId, number>; people?: number; active_sprint?: string | null;
};

export type ProjectFull = Project & {
  members: { user_id: number; name: string; role: Role }[]; sprints: Sprint[]; epics: Issue[]; labels: string[];
};

export type Comment = { id: number; user_id: number; user: string; text: string; origin: string; created_at: string; edited_at: string | null; mine: boolean };
export type TimeEntry = { id: number; user: string; minutes: number; day: string; note: string; mine: boolean };
export type Change = { id: number; what: string; actor: string; before: Record<string, unknown>; after: Record<string, unknown>; undone: boolean; created_at: string; can_undo: boolean };

export type IssueFull = Issue & {
  signal: { id: number; title: string; kb: string | null; kb_name: string; questions: number; last_asked_at: string | null; verified: boolean;
    article: { id: number; number: string | null; title: string; stage: string; kb: string; in_chatbot: boolean } | null;
    recheck: { at: string; fixed: number; total: number; judged: number } | null } | null;
  project: { id: number; key: string; name: string; board: string }; can_edit: boolean; can_admin: boolean;
  sprint: Sprint | null; parent: Issue | null; epic: Issue | null; subtasks: Issue[]; children: Issue[];
  blocked_by: Issue[]; blocks: Issue[]; comments: Comment[]; time: TimeEntry[]; time_total: number; history: Change[];
};

export type Meta = {
  statuses: { id: StatusId; label: string; category: Category }[]; types: IssueType[]; priorities: string[];
  me: { id: number; name: string }; people: { id: number; name: string }[];
};

export const STATUS_ORDER: StatusId[] = ["todo", "doing", "review", "blocked", "done", "dropped"];
export const STATUS_LABEL: Record<StatusId, string> = { todo: "To Do", doing: "In Progress", review: "In Review", blocked: "Blocked", done: "Done", dropped: "Won't Do" };
/** Pill colours per status (blocked is orange: red is the brand). */
export const STATUS_TONE: Record<StatusId, string> = {
  todo: "bg-neutral-100 text-neutral-700", doing: "bg-blue-50 text-blue-700", review: "bg-violet-50 text-violet-700",
  blocked: "bg-orange-50 text-orange-700", done: "bg-emerald-50 text-emerald-700", dropped: "bg-neutral-100 text-neutral-500 line-through",
};
export const STATUS_DOT: Record<StatusId, string> = {
  todo: "#a3a3a3", doing: "#2563eb", review: "#7c3aed", blocked: "#ea580c", done: "#059669", dropped: "#d4d4d4",
};
export const PRIORITIES = ["Lowest", "Low", "Medium", "High", "Highest"];
export const TYPES: IssueType[] = ["epic", "story", "task", "bug", "subtask", "idea", "question", "decision"];
export const TYPE_LABEL: Record<IssueType, string> = {
  epic: "Epic", story: "Story", task: "Task", bug: "Bug", subtask: "Subtask", idea: "Idea", question: "Question", decision: "Decision",
};
export const OPEN: StatusId[] = ["todo", "doing", "review", "blocked"];

export function minutes(m: number): string {
  if (!m) return "0m";
  const h = Math.floor(m / 60), r = m % 60;
  return h ? (r ? `${h}h ${r}m` : `${h}h`) : `${r}m`;
}

export const day = (iso: string | null | undefined) => (iso ? new Date(iso.length === 10 ? `${iso}T12:00:00` : iso).toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "");

export const ORIGIN: Record<string, string> = {
  app: "Worklog", chat: "Orbit chat", claude_code: "Claude Code", claude_ai: "claude.ai", connector: "Claude", import: "claude.ai import",
};

/** What a recorded change says, in words. */
export function describe(c: Change, names?: Record<number, string>): string {
  const a = c.after as Record<string, unknown>, b = c.before as Record<string, unknown>;
  const who = (v: unknown) => (v == null ? "nobody" : names?.[v as number] ?? `#${v}`);
  switch (c.what) {
    case "issue_created": return `created ${a.key ?? "the issue"}`;
    case "issue_edited": return Object.keys(a).map((k) => {
      if (k === "status") return `moved it from ${STATUS_LABEL[b.status as StatusId] ?? b.status} to ${STATUS_LABEL[a.status as StatusId] ?? a.status}`;
      if (k === "assignee_id") return `assigned it to ${who(a.assignee_id)}`;
      if (k === "priority") return `set priority to ${PRIORITIES[a.priority as number]}`;
      if (k === "sprint_id") return a.sprint_id ? "moved it to a sprint" : "moved it to the backlog";
      if (k === "description") return "edited the description";
      if (k === "title") return `renamed it “${a.title}”`;
      return `changed ${k.replace("_id", "").replace("_", " ")}`;
    }).join(", ");
    case "comment_added": return "commented";
    case "time_logged": return `logged ${minutes(a.minutes as number)}`;
    case "update_added": return `added a ${a.kind} update`;
    case "member_set": return a.role ? `made ${who(a.user_id)} ${a.role}` : `removed ${who(a.user_id)}`;
    case "project_created": return `created project ${a.key}`;
    case "project_edited": return `updated ${Object.keys(a).map((k) => k.replace("_", " ")).join(", ")}`;
    case "sprint_created": return `created ${a.name}`;
    case "sprint_edited": return a.state === "active" ? "started the sprint" : a.state === "closed" ? "completed the sprint" : "edited the sprint";
    default: return c.what.replace("_", " ");
  }
}

/** For inline filter dropdowns: the shared input look without its full width. */
export const selectCls = "h-9 rounded-[10px] border border-line bg-white px-2.5 text-sm outline-none focus:border-neutral-400 focus:ring-2 focus:ring-neutral-100";
