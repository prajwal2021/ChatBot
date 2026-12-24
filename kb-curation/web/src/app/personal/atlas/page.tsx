"use client";
/* Atlas: everything you did in Claude, as one map. Conversations come in from Claude Code, the connector, an export or a
   paste; each is kept whole, read for what was decided and what is still open, filed into a project and connected to the
   conversations it continues. Views: the Map, the Timeline, the Ledger, and Connect. */
import { CalendarRange, CircleAlert, GitBranch, ListChecks, Network, Plug, Search, Sparkles, Waypoints } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { useApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import { ErrorNote, Loading } from "@/components/ui";
import { KIND, STATE, type Graph, type ItemKind, type Pick, type Spot, type ThreadState } from "@/lib/atlas";
import { PK_OFF, type Me } from "../bar";
import { Ask, Connect } from "./connect";
import { AtlasMap, type Filter } from "./map";
import { Panel } from "./panel";
import { Reader } from "./reader";
import { Ledger, Timeline } from "./views";
import { Sessions } from "./sessions";

type View = "map" | "timeline" | "sessions" | "ledger" | "connect";
const VIEWS: { id: View; label: string; icon: typeof Network }[] = [
  { id: "map", label: "Map", icon: Network }, { id: "timeline", label: "Timeline", icon: CalendarRange },
  { id: "sessions", label: "Sessions", icon: GitBranch }, { id: "ledger", label: "Ledger", icon: ListChecks }, { id: "connect", label: "Connect", icon: Plug }];

function Welcome({ go }: { go: () => void }) {
  return (
    <div className="grid h-full place-items-center bg-[#fbfbfa] px-6">
      <div className="max-w-xl text-center">
        <span className="mx-auto grid size-14 place-items-center rounded-2xl bg-[#161616] text-white shadow-[0_14px_40px_-16px_rgba(0,0,0,.6)]"><Waypoints className="size-7" /></span>
        <h2 className="mt-5 text-[26px] font-semibold tracking-tight">Your work in Claude, as one map</h2>
        <p className="mt-2 text-[14.5px] leading-relaxed text-neutral-600">Claude forgets as a chat grows, and every new chat starts from nothing. Atlas keeps each conversation whole, pulls out what was decided and what is still open, and shows how your projects and conversations connect. Claude reads it back, so a new chat starts where the last one stopped.</p>
        <button type="button" onClick={go} className="mt-6 rounded-xl bg-brand px-5 py-2.5 text-[14px] font-medium text-white hover:bg-brand-dark">Connect Claude</button>
        <p className="mt-3 text-[12.5px] text-neutral-500">Claude Code syncs by itself. claude.ai and Claude Desktop use the connector. Or import everything so far.</p>
      </div>
    </div>
  );
}

function Atlas() {
  const params = useSearchParams();
  const me = useApi<Me>("/api/me");
  const [busy, setBusy] = useState(false);
  const of = params.get("of") || "";                            // whose Atlas is on screen (a share, or oversight); empty = your own
  const d = useApi<Graph>(me.data?.personal_kb ? `/api/personal/atlas/graph${of ? `?of=${of}` : ""}` : null, busy ? 3500 : 30000);
  const g = d.data;
  const reading = !!g?.threads.some((t) => t.status === "queued" || t.status === "reading");
  if (reading !== busy) setBusy(reading);                       // look again sooner while something is being read
  const view = (params.get("view") as View) || "map";
  const pick = useMemo<Pick>(() => {
    const t = Number(params.get("thread")), p = params.get("project");
    return t ? { type: "thread", id: t } : p === "none" ? { type: "loose" } : Number(p) ? { type: "project", id: Number(p) } : null;
  }, [params]);
  const go = useCallback((next: { view?: View; pick?: Pick }) => {
    const q = new URLSearchParams();
    const v = next.view ?? view, p = next.pick === undefined ? pick : next.pick;
    if (v !== "map") q.set("view", v);
    if (p?.type === "thread") q.set("thread", String(p.id));
    if (p?.type === "project") q.set("project", String(p.id));
    if (p?.type === "loose") q.set("project", "none");
    if (of) q.set("of", of);
    // straight to the address bar (useSearchParams follows it): what is open is this page's own state, nothing to ask the
    // server for. router.replace stops answering once the page was loaded with a query in the address (a reload, a shared link).
    window.history.replaceState(null, "", `${window.location.pathname}${q.size ? `?${q}` : ""}`);
  }, [view, pick, of]);
  const viewOf = useCallback((id: string) => {
    const q = new URLSearchParams();
    if (id) q.set("of", id);
    window.history.replaceState(null, "", `${window.location.pathname}${q.size ? `?${q}` : ""}`);
    d.reload();
  }, [d]);
  const [filter, setFilter] = useState<Filter>({ state: "all", topic: null, q: "" });
  const [spot, setSpot] = useState<Spot | null>(null);
  const [ask, setAsk] = useState<{ project: number | null } | null>(null);
  const [kind, setKind] = useState<ItemKind | "all">("all");
  // ?item=45 (a link from the chat): open its conversation at the words it came from, then keep only the conversation in the address
  const wantItem = Number(params.get("item") ?? 0);
  useEffect(() => {
    if (!wantItem || !g) return;
    const i = g.items.find((x) => x.id === wantItem);
    if (i) setSpot({ thread: i.thread_id, at: i.at, quote: i.quote });   // eslint-disable-line react-hooks/set-state-in-effect
    window.history.replaceState(null, "", `${window.location.pathname}?${new URLSearchParams({ ...(i ? { thread: String(i.thread_id) } : {}), ...(of ? { of } : {}) })}`);
  }, [wantItem, !!g]);   // eslint-disable-line react-hooks/exhaustive-deps
  const reload = d.reload;
  const totals = useMemo(() => ({
    decision: g?.items.filter((i) => i.kind === "decision" && i.status === "active").length ?? 0,
    task: g?.items.filter((i) => i.kind === "task" && i.status === "open").length ?? 0,
    question: g?.items.filter((i) => i.kind === "question" && i.status === "open").length ?? 0,
  }), [g]);

  if (me.data && !me.data.personal_kb) return <div className="p-8"><ErrorNote>{PK_OFF}</ErrorNote></div>;
  if (!g) return d.error ? <div className="p-8"><ErrorNote>{d.error}</ErrorNote></div> : <Loading label="Opening your map…" />;
  const empty = !g.threads.length && !g.waiting.length;
  return (
    <div className="flex h-full flex-col">
      <header className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-2 border-b border-line bg-white px-5 py-2.5">
        <div className="flex items-center gap-2.5">
          <span className="grid size-8 place-items-center rounded-xl bg-[#161616] text-white"><Waypoints className="size-4" /></span>
          <div>
            <h1 className="text-[15px] font-semibold leading-tight tracking-tight">Atlas</h1>
            <p className="text-[11.5px] leading-tight text-neutral-500">{g.read_only ? `${g.viewing.name}'s work in Claude` : "Everything you did in Claude"}</p>
          </div>
          {!!g.viewing.options.length && (
            <select value={of} onChange={(e) => viewOf(e.target.value)} aria-label="Whose Atlas"
              className="ml-1 h-8 max-w-[180px] rounded-lg border border-line bg-white px-2 text-[12.5px] font-medium outline-none focus:border-neutral-400">
              {g.viewing.options.map((o) => <option key={o.id} value={o.self ? "" : String(o.id)}>{o.self ? "You" : o.name}</option>)}
            </select>
          )}
        </div>
        <nav className="flex items-center rounded-xl bg-neutral-100 p-0.5" aria-label="Views">
          {VIEWS.filter((v) => v.id !== "connect" || !g.read_only).map((v) => (
            <button key={v.id} type="button" onClick={() => go({ view: v.id })} aria-current={view === v.id ? "page" : undefined}
              className={cn("flex items-center gap-1.5 rounded-[10px] px-3 py-1.5 text-[13px] font-medium transition-colors", view === v.id ? "bg-white text-ink shadow-sm" : "text-neutral-500 hover:text-ink")}>
              <v.icon className="size-3.5" />{v.label}
              {v.id === "connect" && !!g.waiting.length && <span className="rounded-full bg-brand px-1.5 text-[10px] font-semibold text-white">{g.waiting.length}</span>}
            </button>
          ))}
        </nav>
        {!empty && (
          <div className="hidden items-center gap-1 xl:flex">
            {(["decision", "task", "question"] as const).map((k) => {
              const K = KIND[k];
              return (
                <button key={k} type="button" onClick={() => { setKind(k); go({ view: "ledger" }); }} title={`Open the ${K.many.toLowerCase()} in the Ledger`}
                  className="flex items-center gap-1.5 rounded-lg px-2 py-1 text-[12.5px] text-neutral-600 hover:bg-neutral-100">
                  <K.icon className={cn("size-3.5", K.fg)} /><span className="font-semibold tabular-nums text-ink">{totals[k]}</span>{k === "decision" ? "decisions stand" : k === "task" ? "tasks open" : "questions open"}
                </button>
              );
            })}
          </div>
        )}
        <div className="ml-auto flex items-center gap-2">
          {view === "map" && !empty && (<>
            <label className="relative hidden md:block">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-neutral-400" />
              <input value={filter.q} onChange={(e) => setFilter({ ...filter, q: e.target.value })} placeholder="Find on the map" aria-label="Find on the map"
                className="h-8 w-44 rounded-lg border border-line bg-white pl-8 pr-2 text-[12.5px] outline-none placeholder:text-neutral-400 focus:border-neutral-400" />
            </label>
            <select value={filter.state} onChange={(e) => setFilter({ ...filter, state: e.target.value as ThreadState | "all" })} aria-label="State" className="h-8 rounded-lg border border-line bg-white px-2 text-[12.5px]">
              <option value="all">Every state</option>
              {(Object.keys(STATE) as ThreadState[]).map((s) => <option key={s} value={s}>{STATE[s].label}</option>)}
            </select>
            {!!g.topics.length && (
              <select value={filter.topic ?? ""} onChange={(e) => setFilter({ ...filter, topic: e.target.value || null })} aria-label="Topic" className="hidden h-8 max-w-[160px] rounded-lg border border-line bg-white px-2 text-[12.5px] lg:block">
                <option value="">Every topic</option>
                {g.topics.map((t) => <option key={t.name} value={t.name}>{t.name} ({t.threads.length})</option>)}
              </select>
            )}
          </>)}
          {!empty && <button type="button" onClick={() => setAsk({ project: pick?.type === "project" ? pick.id : null })} className="flex items-center gap-1.5 rounded-xl bg-ink px-3 py-1.5 text-[13px] font-medium text-white hover:bg-neutral-800"><Sparkles className="size-3.5" /> Ask your memory</button>}
        </div>
      </header>
      {g.read_only && <p className="flex shrink-0 items-center gap-2 border-b border-neutral-200 bg-neutral-50 px-5 py-1.5 text-[12.5px] text-neutral-600"><CircleAlert className="size-3.5" /> Viewing {g.viewing.name}&apos;s Atlas. Read only — nothing here can be changed.</p>}
      {!g.ai_on && !empty && <p className="flex shrink-0 items-center gap-2 border-b border-amber-200 bg-amber-50 px-5 py-1.5 text-[12.5px] text-amber-900"><CircleAlert className="size-3.5" /> The AI is off on this server: conversations are kept and searchable, but not read for decisions, tasks or links.</p>}
      <div className="relative flex min-h-0 flex-1">
        <div className="relative min-w-0 flex-1">
          {view === "connect" ? <Connect g={g} reload={reload} />
            : empty ? (g.read_only
                ? <div className="grid h-full place-items-center bg-[#fbfbfa] px-6 text-center text-[13px] text-neutral-500">{g.viewing.name} has nothing in Atlas yet.</div>
                : <Welcome go={() => go({ view: "connect" })} />)
            : view === "map" ? <AtlasMap g={g} filter={filter} pick={pick} onPick={(p) => go({ pick: p })} onSpot={setSpot} me={me.data?.name ?? ""} />
            : view === "timeline" ? <Timeline g={g} pick={pick} onPick={(p) => go({ pick: p })} onSpot={setSpot} reload={reload} />
            : view === "sessions" ? <Sessions g={g} onPick={(p) => go({ pick: p })} onSpot={setSpot} />
            : <Ledger g={g} onPick={(p) => go({ pick: p })} onSpot={setSpot} reload={reload} kind={kind} setKind={setKind} />}
        </div>
        {view !== "connect" && <Panel g={g} pick={pick} onPick={(p) => go({ pick: p })} onSpot={setSpot} onAsk={(project) => setAsk({ project })} reload={reload} />}
      </div>
      {spot && <Reader spot={spot} of={of} onSpot={setSpot} onClose={() => setSpot(null)} />}
      {ask && <Ask g={g} of={of} projectId={ask.project} onSpot={setSpot} onClose={() => setAsk(null)} />}
    </div>
  );
}

export default function AtlasPage() {
  return <Suspense><Atlas /></Suspense>;
}
