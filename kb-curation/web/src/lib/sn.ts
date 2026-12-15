import type { Tone } from "@/components/ui";
import type { Change, DiffLine } from "./api";

/** Types for the ServiceNow curation section. */
export type SnState = "draft" | "review" | "published" | "pending_retirement" | "retired";
export type SnKind = "import" | "update" | "new" | "remove" | "servicenow" | "written" | "edit";
export type SnLinkStatus = "pending" | "ok" | "error" | "checking";
export type WordSeg = { t: "=" | "-" | "+"; s: string };

export type SnArticle = {
  id: number; status: SnState; p_stage: "draft" | "review" | null; flags: string[]; keywords: string[]; title: string; excerpt?: string; content?: string; category_id: number | null; category: string | null;
  number: string | null; sn_state: string | null; kb_url: string | null; kind: SnKind | null; reason: string | null;
  has_approved: boolean; edited: boolean; reviewer: string | null; reviewed_at: string | null; detected_at: string; updated_at: string;
  revision: number; link_id: number | null; event_id: number | null;
};
export type SnArticleDetail = SnArticle & {
  content: string; approved: { title: string; content: string; category_id: number | null } | null; sn_content: string | null;
  valid_to: string | null; template: string | null; sn_updated: string | null;
  diff?: DiffLine[]; added?: number; removed?: number; diff_base: "approved" | "servicenow" | null;
  link: { id: number; url: string; title: string | null } | null;
  word_diff: WordSeg[] | null; same_as_servicenow: boolean; in_release: number | null;
  owner_id: number | null; owner: string | null; review_due: string | null; health: SnHealth | null;
  pages: { id: number; url: string; title: string | null; status: SnLinkStatus; article_id: number | null }[];
  history: { id: number; action: string; actor: string; detail: Record<string, unknown>; created_at: string }[];
};
export type SnLink = {
  id: number; url: string; label: string; title: string | null; category_id: number; category: string | null; article_id: number | null;
  schedule_hours: number | null; next_run_at: string | null; last_checked_at: string | null; last_changed_at: string | null;
  status: SnLinkStatus; error: string | null; created_by: string; created_at: string;
  last_change: { id: number; added: number; removed: number } | null;   // its newest page change, if any
  waiting?: number;   // suggestions made from this page that are still in To do
};
export type SnCategory = {
  id: number; name: string; path: string; parent_id: number | null; active: boolean; depth: number;
  open: boolean;   // false: only a folder on the way to the user's categories; nothing can be added to it
  total: number; waiting: number; published: number; links: SnLink[];
  local?: boolean;  // made in KB Curation, not imported from ServiceNow: can be renamed, and deleted while empty
};
export type SnDecision = { action: "update" | "remove" | "new" | "none"; article_id?: number; title: string; reason: string; result?: string };
export type SnEvent = {
  id: number; kind: "baseline" | "changed" | "audit" | "error"; trigger: string; actor: string; added: number; removed: number;
  summary: string; error: string | null; created_at: string; proposals: number;
  link: { id: number; url: string; title: string | null; category: string | null };
  diff?: DiffLine[]; decisions?: SnDecision[];
};
export type SnVersion = {
  id: number; number: number; note: string; created_by: string; created_at: string;
  stats: { added?: number; modified?: number; removed?: number; total?: number };
  items?: { entry_id: number; title: string; content: string; category: string; labels: string[]; number: string | null; source_url: string | null }[];
  changes?: Change[];
};
export type SnOverview = {
  releases: boolean;   // true for admins: only they see releases
  imported: boolean; import: { at: string; by: string; articles: number; categories?: number } | null;
  articles: Record<SnState, number>; waiting: number; waiting_by_kind: Record<string, number>; live: number; categories: number;
  links: { total: number; error: number; checking: number };
  published: SnVersion | null; unpublished: { added: number; modified: number; removed: number }; unpublished_total: number;
  recent: SnEvent[]; ai: boolean; model: string;
};

export const SN_STATE: Record<SnState, { label: string; tone: Tone }> = {
  draft: { label: "Draft", tone: "neutral" },
  review: { label: "In review", tone: "amber" },
  published: { label: "Published", tone: "green" },
  pending_retirement: { label: "Pending retirement", tone: "orange" },
  retired: { label: "Retired", tone: "neutral" },
};

export const KIND_LABEL: Record<SnKind, { label: string; tone: "blue" | "amber" | "violet" | "orange" }> = {
  import: { label: "From ServiceNow", tone: "blue" },
  update: { label: "AI update", tone: "amber" },
  new: { label: "New from link", tone: "violet" },
  remove: { label: "Retirement suggested", tone: "orange" },   // by the AI, a person or ServiceNow
  servicenow: { label: "Changed in ServiceNow", tone: "blue" },
  written: { label: "Written here", tone: "violet" },
  edit: { label: "Edit", tone: "amber" },
};

/** GET /api/chatbots/{key}/servicenow/insights (see backend/app/insights.py). */
export type SnInsights = {
  generated_at: string; weeks: number; since: string;
  articles: Record<SnState, number>; total: number; live: number; internal: number;
  stale: { days: number; count: number; oldest: { id: number; title: string; days: number }[] };
  todo: { total: number; kinds: Partial<Record<SnKind, number>>; ages: { label: string; count: number }[];
          oldest: { id: number; title: string; days: number; kind: SnKind }[] };
  decisions: { total: number; by_week: { week: string; published: number; sent_back: number; retired: number }[];
               people: { name: string; count: number }[] };
  ai: { suggested: number; accepted: number; rejected: number; waiting: number; accept_rate: number | null; median_hours: number | null };
  pages: { total: number; ok: number; error: number; pending: number; checks: { changed: number; reviewed: number; error: number };
           last_checked: string | null; broken: { id: number; url: string; title: string; status: SnLinkStatus; error: string | null; failures: number }[] };
  coverage: { live: number; covered: number; gaps: { category_id: number; category: string; articles: number }[] };
  releases: null | {
    latest: { number: number; at: string; by: string; days: number } | null; unreleased: number;
    unreleased_counts: { added?: number; modified?: number; removed?: number };
    recent: { number: number; at: string; by: string; note: string; stats: { added?: number; modified?: number; removed?: number; total?: number } }[];
  };
};

/** One article's health: 100 = nothing wrong known. Reasons say, in plain words, what took points away. */
export type SnHealth = { score: number; level: "good" | "watch" | "attention"; reasons: string[] };
export type SnHealthRow = SnHealth & { id: number; number: string | null; title: string; owner_id: number | null; owner: string | null;
  review_due: string | null; overdue: boolean; views: number; questions: number };
export type SnHealthReport = { total: number; counts: Record<SnHealth["level"], number>; average: number | null; no_owner: number; overdue: number;
  due_soon: number; mine: number; articles: SnHealthRow[]; more: number; people: { id: number; name: string }[] };
export const HEALTH_LABEL: Record<SnHealth["level"], string> = { good: "Good", watch: "Worth a look", attention: "Needs attention" };
