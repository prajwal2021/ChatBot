"use client";
/* The map: a mind map that grows to the right. You → your projects → the conversations in each → (for the one you
   picked) what was decided, is still to do, is open, was finished. Curved lines on the right of the conversations show
   how they connect: one continues another, depends on it, supersedes it, or is related. Cards are HTML, lines are SVG,
   both inside one layer that pans and zooms. */
import { ChevronDown, ChevronRight, CircleAlert, ClipboardPaste, FileDown, Inbox, Loader2, Maximize2, MessageSquare, Minus, Plus, Terminal } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { cn, plural } from "@/lib/utils";
import { DONE_ICON, KIND, LINK, LOOSE_COLOR, STATE, counts, day, live, type AItem, type AProject, type AThread, type Graph, type ItemKind, type LinkKind,
  type Pick, type Spot, type ThreadState } from "@/lib/atlas";

export type Filter = { state: ThreadState | "all"; topic: string | null; q: string };

const ROOT = { w: 204, h: 64 }, P = { x: 290, w: 272, h: 70 }, T = { x: 290 + 272 + 92, w: 300, h: 58 }, I = { x: 290 + 272 + 92 + 300 + 132, w: 330, h: 50 };
const GAP = 10, GROUP = 30, FEW = 6, ITEMS_SHOWN = 14;
const ORDER: ItemKind[] = ["decision", "task", "question", "milestone", "highlight"];
const ORIGIN_ICON = { claude_code: Terminal, connector: MessageSquare, import: FileDown, paste: ClipboardPaste };

type Box = { key: string; x: number; y: number; w: number; h: number };
type PNode = Box & { type: "project"; p: AProject | null; threads: number; open: number; last: string | null; collapsed: boolean; color: string };
type TNode = Box & { type: "thread"; t: AThread; color: string; c: ReturnType<typeof counts> };
type MNode = Box & { type: "more"; pid: number; n: number; color: string };
type INode = Box & { type: "item"; i: AItem } | Box & { type: "rest"; n: number; tid: number };
type Edge = { key: string; d: string; color: string };
type Arc = { key: string; d: string; kind: LinkKind; why: string; src: number; dst: number; lx: number; ly: number };
type Layout = { root: Box; projects: PNode[]; threads: TNode[]; more: MNode[]; items: INode[]; edges: Edge[]; arcs: Arc[]; w: number; h: number };

const curve = (x1: number, y1: number, x2: number, y2: number) => { const m = (x2 - x1) / 2; return `M${x1},${y1} C${x1 + m},${y1} ${x2 - m},${y2} ${x2},${y2}`; };

function layout(g: Graph, f: Filter, open: number | null, collapsed: Set<number>, all: Set<number>): Layout {
  const q = f.q.trim().toLowerCase();
  const items = new Map<number, AItem[]>();
  for (const i of g.items) { const a = items.get(i.thread_id); if (a) a.push(i); else items.set(i.thread_id, [i]); }
  const keep = (t: AThread) => (f.state === "all" || t.state === f.state) && (!q || t.title.toLowerCase().includes(q) || t.summary.toLowerCase().includes(q)
    || t.topics.some((x) => x.toLowerCase().includes(q)) || (items.get(t.id) ?? []).some((i) => i.text.toLowerCase().includes(q)));
  const filtering = f.state !== "all" || !!q;
  const groups: { p: AProject | null; id: number; threads: AThread[] }[] = g.projects.map((p) => ({ p, id: p.id, threads: g.threads.filter((t) => t.project_id === p.id && keep(t)) }));
  const loose = g.threads.filter((t) => t.project_id == null && keep(t));
  if (loose.length) groups.push({ p: null, id: 0, threads: loose });
  const out: Layout = { root: { key: "root", x: 0, y: 0, ...ROOT }, projects: [], threads: [], more: [], items: [], edges: [], arcs: [], w: 0, h: 0 };
  let y = 0;
  const at = new Map<number, TNode>();
  for (const grp of groups) {
    if (filtering && !grp.threads.length) continue;
    const color = grp.p?.color || LOOSE_COLOR;
    const isCollapsed = collapsed.has(grp.id);
    const top = y;
    const shown = isCollapsed ? [] : all.has(grp.id) || filtering || grp.threads.length <= FEW + 1 ? grp.threads : grp.threads.slice(0, FEW);
    // the picked conversation is always shown, even beyond the first few
    if (!isCollapsed && open && !shown.some((t) => t.id === open)) { const t = grp.threads.find((x) => x.id === open); if (t) shown.push(t); }
    for (const t of shown) {
      const mine = open === t.id ? [...(items.get(t.id) ?? [])].sort((a, b) => ORDER.indexOf(a.kind) - ORDER.indexOf(b.kind) || Number(live(b)) - Number(live(a)) || a.id - b.id) : [];
      const list = mine.slice(0, ITEMS_SHOWN), rest = mine.length - list.length;
      const rows = list.length + (rest > 0 ? 1 : 0);
      const block = Math.max(T.h, rows * (I.h + 8) - 8);
      const node: TNode = { type: "thread", key: `t${t.id}`, t, x: T.x, y: y + (block - T.h) / 2, w: T.w, h: T.h, color, c: counts(items.get(t.id) ?? []) };
      out.threads.push(node);
      at.set(t.id, node);
      list.forEach((i, n) => out.items.push({ type: "item", key: `i${i.id}`, i, x: I.x, y: y + n * (I.h + 8), w: I.w, h: I.h }));
      if (rest > 0) out.items.push({ type: "rest", key: `r${t.id}`, n: rest, tid: t.id, x: I.x, y: y + list.length * (I.h + 8), w: I.w, h: I.h });
      for (const it of out.items.slice(out.items.length - rows))
        out.edges.push({ key: `e${it.key}`, d: curve(T.x + T.w, node.y + T.h / 2, it.x, it.y + it.h / 2), color: it.type === "item" ? KIND[it.i.kind].hex : "#a3a3a3" });
      y += block + GAP;
    }
    const hidden = grp.threads.length - shown.length;
    if (!isCollapsed && hidden > 0) {
      out.more.push({ type: "more", key: `m${grp.id}`, pid: grp.id, n: hidden, x: T.x, y, w: T.w, h: 34, color });
      y += 34 + GAP;
    }
    const bottom = Math.max(y - GAP, top + P.h);
    const py = (top + bottom) / 2 - P.h / 2;
    const all_ = (grp.p ? g.threads.filter((t) => t.project_id === grp.p!.id) : loose);
    out.projects.push({ type: "project", key: `p${grp.id}`, p: grp.p, x: P.x, y: py, w: P.w, h: P.h, color, collapsed: isCollapsed, threads: all_.length,
      open: all_.reduce((n, t) => n + counts(items.get(t.id) ?? []).openTasks, 0), last: all_[0]?.last_at ?? grp.p?.last_activity_at ?? null });
    for (const n of [...out.threads.filter((t) => shown.includes(t.t)), ...out.more.filter((m) => m.pid === grp.id)])
      out.edges.push({ key: `e${n.key}`, d: curve(P.x + P.w, py + P.h / 2, n.x, n.y + n.h / 2), color });
    y = bottom + GROUP;
  }
  out.h = Math.max(y - GROUP, ROOT.h);
  out.root.y = out.h / 2 - ROOT.h / 2;
  for (const p of out.projects) out.edges.push({ key: `e${p.key}`, d: curve(ROOT.w, out.root.y + ROOT.h / 2, p.x, p.y + p.h / 2), color: p.color });
  for (const ln of g.links) {
    const a = at.get(ln.src), b = at.get(ln.dst);
    if (!a || !b) continue;
    const x = T.x + T.w, y1 = a.y + T.h / 2, y2 = b.y + T.h / 2, bulge = Math.min(104, 34 + Math.abs(y2 - y1) * 0.22);
    out.arcs.push({ key: `l${ln.id}`, d: `M${x + 2},${y1} C${x + bulge},${y1} ${x + bulge},${y2} ${x + 7},${y2}`, kind: ln.kind, why: ln.why, src: ln.src, dst: ln.dst,
      lx: x + bulge * 0.75, ly: (y1 + y2) / 2 });
  }
  out.w = out.items.length ? I.x + I.w : T.x + T.w + 110;
  return out;
}

export function AtlasMap({ g, filter, pick, onPick, onSpot, me }: { g: Graph; filter: Filter; pick: Pick; onPick: (p: Pick) => void; onSpot: (s: Spot) => void; me: string }) {
  const [collapsed, setCollapsed] = useState<Set<number>>(new Set());
  const [all, setAll] = useState<Set<number>>(new Set());
  const [hover, setHover] = useState<number | null>(null);
  const [view, setView] = useState({ x: 40, y: 40, k: 1 });
  const [smooth, setSmooth] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const drag = useRef<{ x: number; y: number; vx: number; vy: number; moved: boolean } | null>(null);
  const open = pick?.type === "thread" ? pick.id : null;
  const L = useMemo(() => layout(g, filter, open, collapsed, all), [g, filter, open, collapsed, all]);

  const fit = useCallback((animate = true) => {
    const el = box.current;
    if (!el) return;
    const w = el.clientWidth, h = el.clientHeight;
    const k = Math.max(0.62, Math.min(1, (w - 96) / L.w, (h - 96) / L.h));    // never so small that the cards can't be read: a big map scrolls instead
    setSmooth(animate);
    setView({ k, x: Math.max(48, (w - L.w * k) / 2), y: L.h * k < h - 96 ? (h - L.h * k) / 2 : 48 });
  }, [L.w, L.h]);

  const [width, setWidth] = useState(0);                        // of the map itself: it gets narrower when the panel opens beside it
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setWidth(el.clientWidth));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const fitted = useRef(false);
  useLayoutEffect(() => { if (!fitted.current && g.threads.length) { fitted.current = true; fit(false); } }, [fit, g.threads.length]);

  // the map got narrower or wider (the panel opened or closed beside it): with no conversation picked, fit it again
  useEffect(() => { if (fitted.current && width && open == null) fit(); }, [width]);   // eslint-disable-line react-hooks/exhaustive-deps

  // bring the picked conversation (and what fans out of it) into view when it isn't
  useEffect(() => {
    const el = box.current, node = open ? L.threads.find((t) => t.t.id === open) : null;
    if (!el || !node) return;
    setView((v) => {
      const right = (L.items.length ? I.x + I.w : node.x + node.w) * v.k + v.x, top = node.y * v.k + v.y, bottom = (node.y + node.h) * v.k + v.y;
      let { x, y } = v;
      if (right > el.clientWidth - 24) x -= right - (el.clientWidth - 24);
      if (node.x * v.k + x < 24) x = 24 - node.x * v.k;
      if (top < 70) y += 70 - top;
      if (bottom > el.clientHeight - 60) y -= bottom - (el.clientHeight - 60);
      if (x === v.x && y === v.y) return v;
      setSmooth(true);
      return { ...v, x, y };
    });
  }, [open, L.items.length, width]);   // eslint-disable-line react-hooks/exhaustive-deps -- when the pick changes, its items arrive, or the map gets narrower

  useEffect(() => {                                             // two fingers or the wheel pan; pinch or ⌘/Ctrl + wheel zooms at the pointer
    const el = box.current;
    if (!el) return;
    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      setSmooth(false);
      const r = el.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top;
      setView((v) => {
        if (!(e.ctrlKey || e.metaKey)) return { ...v, x: v.x - e.deltaX, y: v.y - e.deltaY };
        const k = Math.max(0.3, Math.min(1.6, v.k * Math.exp(-e.deltaY * 0.01)));
        return { k, x: mx - ((mx - v.x) / v.k) * k, y: my - ((my - v.y) / v.k) * k };
      });
    };
    el.addEventListener("wheel", wheel, { passive: false });
    return () => el.removeEventListener("wheel", wheel);
  }, []);

  const zoom = (by: number) => {
    const el = box.current;
    if (!el) return;
    setSmooth(true);
    setView((v) => { const k = Math.max(0.3, Math.min(1.6, v.k * by)), mx = el.clientWidth / 2, my = el.clientHeight / 2; return { k, x: mx - ((mx - v.x) / v.k) * k, y: my - ((my - v.y) / v.k) * k }; });
  };

  const down = (e: React.PointerEvent) => {
    if ((e.target as HTMLElement).closest("[data-node],[data-ui]")) return;
    drag.current = { x: e.clientX, y: e.clientY, vx: view.x, vy: view.y, moved: false };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    setSmooth(false);
  };
  const move = (e: React.PointerEvent) => {
    const d = drag.current;
    if (!d) return;
    if (Math.abs(e.clientX - d.x) + Math.abs(e.clientY - d.y) > 3) d.moved = true;
    setView((v) => ({ ...v, x: d.vx + e.clientX - d.x, y: d.vy + e.clientY - d.y }));
  };
  const up = () => { const d = drag.current; drag.current = null; if (d && !d.moved) onPick(null); };

  // what is lit: the conversation under the pointer (or picked) and everything it connects to; or the topic's threads
  const focus = hover ?? open;
  const near = useMemo(() => {
    if (focus == null) return null;
    const s = new Set<number>([focus]);
    for (const ln of g.links) { if (ln.src === focus) s.add(ln.dst); if (ln.dst === focus) s.add(ln.src); }
    return s;
  }, [focus, g.links]);
  const topic = useMemo(() => (filter.topic ? new Set(g.topics.find((x) => x.name === filter.topic)?.threads ?? []) : null), [filter.topic, g.topics]);
  const dim = (id: number) => (topic ? !topic.has(id) : near != null && hover != null && !near.has(id));
  const toggle = (id: number) => setCollapsed((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const place = (b: Box): React.CSSProperties => ({ transform: `translate(${b.x}px, ${b.y}px)`, width: b.w, height: b.h });

  return (
    <div ref={box} onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up}
      className="relative h-full w-full cursor-grab touch-none select-none overflow-hidden bg-[#fbfbfa] active:cursor-grabbing"
      style={{ backgroundImage: "radial-gradient(#dcdcd8 1px, transparent 1px)", backgroundSize: `${22 * view.k}px ${22 * view.k}px`, backgroundPosition: `${view.x}px ${view.y}px` }}>
      <div className="absolute left-0 top-0 origin-top-left" style={{ transform: `translate(${view.x}px, ${view.y}px) scale(${view.k})`, transition: smooth ? "transform .28s cubic-bezier(.2,.7,.2,1)" : undefined, width: L.w, height: L.h }}>
        <svg className="pointer-events-none absolute left-0 top-0 overflow-visible" width={L.w} height={L.h}>
          <defs>
            {(Object.keys(LINK) as LinkKind[]).map((k) => (
              <marker key={k} id={`arrow-${k}`} viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                <path d="M 0 1 L 9 5 L 0 9 z" fill={LINK[k].color} />
              </marker>
            ))}
          </defs>
          {L.edges.map((e) => <path key={e.key} d={e.d} fill="none" stroke={e.color} strokeOpacity={0.38} strokeWidth={1.6} style={{ transition: "d .25s ease" }} />)}
          {L.arcs.map((a) => {
            const on = focus != null && (a.src === focus || a.dst === focus);
            const directed = a.kind === "continues" || a.kind === "depends_on" || a.kind === "supersedes";
            return <path key={a.key} d={a.d} fill="none" stroke={LINK[a.kind].color} strokeWidth={on ? 2.4 : 1.6} strokeDasharray={LINK[a.kind].dash}
              strokeOpacity={focus == null ? 0.75 : on ? 1 : 0.14} markerEnd={directed ? `url(#arrow-${a.kind})` : undefined} style={{ transition: "d .25s ease, stroke-opacity .15s" }} />;
          })}
        </svg>

        <div data-node className="absolute left-0 top-0 flex flex-col justify-center rounded-2xl bg-[#161616] px-4 text-white shadow-[0_10px_30px_-12px_rgba(0,0,0,.5)] transition-transform duration-300" style={place(L.root)}>
          <span className="truncate text-[14px] font-semibold tracking-tight">{me || "You"}</span>
          <span className="text-[11.5px] text-neutral-400">{plural(g.projects.length, "project")} · {plural(g.threads.length, "conversation")}</span>
        </div>

        {L.projects.map((n) => {
          const sel = n.p ? pick?.type === "project" && pick.id === n.p.id : pick?.type === "loose";
          return (
            <div key={n.key} data-node style={place(n)} className="group absolute left-0 top-0 transition-transform duration-300">
              <button type="button" onClick={() => onPick(n.p ? { type: "project", id: n.p.id } : { type: "loose" })} aria-pressed={sel}
                className={cn("relative flex h-full w-full cursor-pointer flex-col justify-center overflow-hidden rounded-2xl border bg-white pl-5 pr-9 text-left shadow-[0_1px_2px_rgba(0,0,0,.05)] transition-shadow hover:shadow-[0_6px_18px_-8px_rgba(0,0,0,.25)]",
                  sel ? "border-ink ring-2 ring-ink/80" : n.p ? "border-neutral-200" : "border-dashed border-neutral-300")}>
                <span className="absolute inset-y-0 left-0 w-[5px]" style={{ background: n.color }} />
                <span className="flex items-center gap-1.5">
                  {!n.p && <Inbox className="size-3.5 shrink-0 text-neutral-400" />}
                  <span className="truncate text-[14px] font-semibold tracking-tight text-ink">{n.p?.name ?? "Not in a project yet"}</span>
                  {n.p && n.p.status !== "active" && <span className="shrink-0 rounded-full bg-neutral-100 px-1.5 text-[10px] font-medium uppercase tracking-wide text-neutral-500">{n.p.status}</span>}
                </span>
                <span className="mt-0.5 truncate text-[11.5px] text-neutral-500">
                  {plural(n.threads, "conversation")}{n.open ? ` · ${n.open} open ${n.open === 1 ? "task" : "tasks"}` : n.last ? ` · ${day(n.last)}` : ""}
                </span>
              </button>
              {n.threads > 0 && (
                <button type="button" onClick={() => toggle(n.p?.id ?? 0)} aria-label={n.collapsed ? "Show its conversations" : "Hide its conversations"}
                  className="absolute right-2 top-1/2 grid size-6 -translate-y-1/2 cursor-pointer place-items-center rounded-full border border-line bg-white text-neutral-500 hover:border-neutral-400 hover:text-ink">
                  {n.collapsed ? <ChevronRight className="size-3.5" /> : <ChevronDown className="size-3.5" />}
                </button>
              )}
            </div>
          );
        })}

        {L.threads.map((n) => {
          const t = n.t, sel = open === t.id, Icon = ORIGIN_ICON[t.origin];
          return (
            <button key={n.key} data-node type="button" style={{ ...place(n), opacity: dim(t.id) ? 0.32 : 1 }} onClick={() => onPick({ type: "thread", id: t.id })}
              onMouseEnter={() => setHover(t.id)} onMouseLeave={() => setHover(null)} aria-pressed={sel} title={t.title}
              className={cn("absolute left-0 top-0 flex cursor-pointer flex-col justify-center rounded-xl border bg-white px-3 text-left shadow-[0_1px_2px_rgba(0,0,0,.04)] transition-[transform,opacity,box-shadow] duration-300 hover:shadow-[0_6px_18px_-8px_rgba(0,0,0,.28)]",
                sel ? "border-ink ring-2 ring-ink/80" : "border-neutral-200")}>
              <span className="flex items-center gap-2">
                <span className="size-2 shrink-0 rounded-full" style={{ background: STATE[t.state].dot }} title={STATE[t.state].label} />
                <span className="truncate text-[13px] font-medium text-ink">{t.title}</span>
              </span>
              <span className="mt-1 flex items-center gap-2 text-[11px] text-neutral-500">
                <Icon className="size-3 shrink-0" />
                <span className="shrink-0">{day(t.last_at)}</span>
                {t.status === "reading" || t.status === "queued" ? <span className="flex items-center gap-1 text-neutral-500"><Loader2 className="size-3 animate-spin" /><span className="shimmer">{t.status === "reading" ? "Reading" : "Waiting to be read"}</span></span>
                  : t.status === "error" ? <span className="flex items-center gap-1 text-orange-600"><CircleAlert className="size-3" /> Couldn’t be read</span>
                  : <span className="ml-auto flex shrink-0 items-center gap-2">
                      {(["decision", "task", "question"] as const).map((k) => {
                        const v = k === "decision" ? n.c.decision : k === "task" ? n.c.openTasks : n.c.openQuestions, K = KIND[k];
                        return v ? <span key={k} className={cn("flex items-center gap-0.5 font-medium", K.fg)} title={`${v} ${k === "decision" ? "decisions" : k === "task" ? "open tasks" : "open questions"}`}><K.icon className="size-3" />{v}</span> : null;
                      })}
                    </span>}
              </span>
            </button>
          );
        })}

        {L.more.map((n) => (
          <button key={n.key} data-node type="button" style={place(n)} onClick={() => setAll((s) => new Set(s).add(n.pid))}
            className="absolute left-0 top-0 cursor-pointer rounded-xl border border-dashed border-neutral-300 bg-white/70 px-3 text-left text-[12px] font-medium text-neutral-500 transition-transform duration-300 hover:border-neutral-400 hover:text-ink">
            + {n.n} earlier {n.n === 1 ? "conversation" : "conversations"}
          </button>
        ))}

        {L.items.map((n) => {
          if (n.type === "rest") return <div key={n.key} data-node style={place(n)} className="rise absolute left-0 top-0 flex items-center rounded-lg border border-dashed border-neutral-300 px-3 text-[12px] text-neutral-500">+ {n.n} more in the panel</div>;
          const i = n.i, K = KIND[i.kind], off = !live(i), Icon = i.status === "done" || i.status === "answered" ? DONE_ICON : K.icon;
          return (
            <button key={n.key} data-node type="button" style={place(n)} title={i.text} onClick={() => onSpot({ thread: i.thread_id, at: i.at, quote: i.quote })}
              className={cn("rise absolute left-0 top-0 flex cursor-pointer items-center gap-2 rounded-lg border px-2.5 text-left transition-[transform,box-shadow] duration-300 hover:shadow-[0_6px_16px_-8px_rgba(0,0,0,.3)]", K.bg, K.ring, off && "opacity-55")}>
              <Icon className={cn("size-3.5 shrink-0", K.fg)} />
              <span className={cn("line-clamp-2 text-[12px] leading-snug text-neutral-800", off && "line-through decoration-neutral-400")}>{i.text}</span>
            </button>
          );
        })}

        {focus != null && L.arcs.filter((a) => a.src === focus || a.dst === focus).map((a) => (
          <span key={a.key} className="pointer-events-none absolute left-0 top-0 -translate-x-1/2 -translate-y-1/2 whitespace-nowrap rounded-full border bg-white px-1.5 py-px text-[10px] font-medium shadow-sm"
            style={{ left: a.lx, top: a.ly, color: LINK[a.kind].color, borderColor: LINK[a.kind].color }}>{a.kind.replace("_", " ")}</span>
        ))}
      </div>

      <div data-ui className="absolute bottom-4 left-4 hidden flex-wrap items-center md:flex gap-x-3.5 gap-y-1 rounded-xl border border-line bg-white/90 px-3 py-1.5 text-[11px] text-neutral-600 shadow-sm backdrop-blur">
        {(Object.keys(STATE) as ThreadState[]).map((s) => <span key={s} className="flex items-center gap-1.5"><span className="size-2 rounded-full" style={{ background: STATE[s].dot }} />{STATE[s].label}</span>)}
        <span className="h-3 w-px bg-neutral-200" />
        {(["continues", "depends_on", "supersedes", "related"] as LinkKind[]).map((k) => (
          <span key={k} className="flex items-center gap-1.5"><svg width="22" height="6"><line x1="1" y1="3" x2="21" y2="3" stroke={LINK[k].color} strokeWidth="2" strokeDasharray={LINK[k].dash} /></svg>{k.replace("_", " ")}</span>
        ))}
      </div>
      <div data-ui className="absolute bottom-4 right-4 flex items-center overflow-hidden rounded-xl border border-line bg-white shadow-sm">
        <button type="button" onClick={() => zoom(1 / 1.25)} aria-label="Zoom out" className="grid size-8 place-items-center text-neutral-600 hover:bg-neutral-100"><Minus className="size-3.5" /></button>
        <span className="w-11 text-center text-[11px] tabular-nums text-neutral-500">{Math.round(view.k * 100)}%</span>
        <button type="button" onClick={() => zoom(1.25)} aria-label="Zoom in" className="grid size-8 place-items-center text-neutral-600 hover:bg-neutral-100"><Plus className="size-3.5" /></button>
        <button type="button" onClick={() => fit()} aria-label="Fit the map to the window" title="Fit to window" className="grid size-8 place-items-center border-l border-line text-neutral-600 hover:bg-neutral-100"><Maximize2 className="size-3.5" /></button>
      </div>
    </div>
  );
}
