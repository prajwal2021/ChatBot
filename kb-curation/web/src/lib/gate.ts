// Release check: each chatbot's test questions, run against a KB version before it is published.
export type GateResult = {
  qid: number; question: string; expect: "answer" | "decline"; reference: string; answer: string;
  pass: boolean | null; reason: string; answered: boolean | null; ms: number | null; error?: string | null;
  was?: boolean | null;      // on the baseline (the live version): passed, failed, or not asked
  accepted?: string;          // who accepted this answer as the new reference
  varies?: boolean;           // failed, passed when asked again: answers to it vary
  varies_on_both?: boolean;   // failed twice here, and the live version failed when asked again too: unstable, not worse
  first_answer?: string;      // the first (failing) answer, when it was asked again
};
export type GateRun = {
  id: number; target: "live" | "draft"; version: number | null; fingerprint: string; status: "running" | "done" | "failed";
  started_by: string; started_at: string; finished_at: string | null; baseline_id: number | null;
  total: number; done: number; passed: number; regressions: number; fixed: number; failed: number; unjudged: number; unclear: number;
  error: string | null; results?: GateResult[];
  publish?: { published: number | null; message: string } | null;   // "publish when it passes": what happened
};
export type GateState = {
  configured: boolean; required: boolean; questions: number; live_version: number | null; changed: boolean;
  ok: boolean; message: string; running: GateRun | null; last: GateRun | null; runs?: GateRun[];
  publish_after: { run: number; note: string } | null;   // a check is running and publishes the draft if it passes
};
export type GateQuestion = {
  id: number; question: string; expect: "answer" | "decline"; reference: string; note: string; active: boolean;
  source: string; created_by: string; created_at: string; updated_at: string;
};

export const runLabel = (r: GateRun) => r.target === "live" ? `Live version ${r.version ?? ""}`.trim()
  : r.version ? `Draft after version ${r.version}` : "First version";

/** Needs a person: fails with nothing on the live version to compare, or couldn't be judged (mirrors gate.unclear). */
export const unclear = (x: GateResult) => x.pass === false ? x.was == null : x.pass === null ? x.was !== false : false;
