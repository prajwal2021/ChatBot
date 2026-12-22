"use client";
import { ChevronDown, CornerDownLeft, FileText, FolderOpen, Lock, MessageSquare, MoreHorizontal, NotebookPen, PanelLeftClose, PanelLeftOpen,
  Pencil, Plus, Search, Star, StarOff, Trash2, Users, Waypoints, X } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, useApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import { useToast } from "@/components/ui";
import type { Me } from "./bar";

/* The Personal KB workspace around every page, as Claude lays it out: a side menu with New chat, Search (⌘K), Projects,
   Team KB, your starred chats and your recent chats from every project; and the ⌘K palette that finds projects, chats
   (by title or anything said in them) and sources. Pages tell the menu a chat changed with chatsChanged(). */

export type RailChat = { id: number; title: string; updated_at: string; starred: boolean; project_id: number | null;
  project: { id: number; name: string } | null; team: boolean; quick?: boolean; snippet?: string };
type ProjectLite = { id: number; name: string; updated_at: string; role: string };
type Found = { projects: { id: number; name: string; description: string }[]; chats: RailChat[];
  sources: { id: number; title: string; kind: string; project: { id: number; name: string }; snippet: string }[] };

const EVENT = "pk:chats";
/** Tell the side menu that a chat was created, renamed, starred or deleted. */
export const chatsChanged = () => window.dispatchEvent(new Event(EVENT));
/** Open the ⌘K palette from anywhere. */
export const openSearch = () => window.dispatchEvent(new Event("pk:search"));

export const CHAT = "/personal/chat";                              // the instant chat: no project, your whole Personal KB and Atlas
export const chatHref = (c: RailChat) => (c.quick ? `${CHAT}?chat=${c.id}` : c.team ? `/personal/team?chat=${c.id}` : `/personal/${c.project_id}?chat=${c.id}`);
export const chatPlace = (c: RailChat) => (c.quick ? "Chat" : c.team ? "Team KB" : c.project?.name);

/** Open the instant chat (a new one, or one of yours). Already on its page, only the address changes: the page follows it. */
function useOpenChat() {
  const router = useRouter(), path = usePathname();
  return useCallback((href: string = CHAT) => {
    if (path === CHAT) window.history.pushState(null, "", `${process.env.NEXT_PUBLIC_BASE_PATH ?? ""}${href}`);
    else router.push(href);
  }, [router, path]);
}

function bucket(iso: string): string {
  const d = new Date(iso), now = new Date();
  const day = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = (day(now) - day(d)) / 86400000;
  return diff < 1 ? "Today" : diff < 2 ? "Yesterday" : diff < 7 ? "Previous 7 days" : diff < 30 ? "Previous 30 days" : "Older";
}

function useChats() {
  const recent = useApi<RailChat[]>("/api/personal/chats?limit=40", 30000);
  const starred = useApi<RailChat[]>("/api/personal/chats?starred=1&limit=50", 30000);
  const { reload: r1 } = recent, { reload: r2 } = starred;
  useEffect(() => {
    const h = () => { r1(); r2(); };
    window.addEventListener(EVENT, h);
    return () => window.removeEventListener(EVENT, h);
  }, [r1, r2]);
  return { recent: recent.data ?? [], starred: starred.data ?? [], loaded: !!recent.data };
}

/** One chat in the menu: click to open; ⋯ to star, rename or delete. */
function ChatRow({ c, active, collapsedPlace }: { c: RailChat; active: boolean; collapsedPlace?: boolean }) {
  const toast = useToast();
  const router = useRouter();
  const [menu, setMenu] = useState(false);
  const [renaming, setRenaming] = useState<string | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!menu) return;
    const h = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setMenu(false); };
    window.addEventListener("mousedown", h);
    return () => window.removeEventListener("mousedown", h);
  }, [menu]);
  const base = c.quick ? "/api/personal/quick" : c.team ? "/api/personal/team" : `/api/personal/projects/${c.project_id}`;
  const openChat = useOpenChat();
  const change = async (body: { title?: string; starred?: boolean }) => {
    try { await api(`${base}/chats/${c.id}`, { method: "PATCH", body }); chatsChanged(); } catch (e) { toast((e as Error).message, true); }
  };
  const remove = async () => {
    setMenu(false);
    if (!window.confirm(`Delete “${c.title}”? This cannot be undone.`)) return;
    try {
      await api(`${base}/chats/${c.id}`, { method: "DELETE" });
      chatsChanged();
      if (active) { if (c.quick) openChat(); else router.push(c.team ? "/personal/team" : `/personal/${c.project_id}`); }
    } catch (e) { toast((e as Error).message, true); }
  };
  if (renaming !== null) {
    return (
      <form onSubmit={(e) => { e.preventDefault(); if (renaming.trim()) change({ title: renaming.trim() }); setRenaming(null); }} className="px-1 py-0.5">
        <input autoFocus value={renaming} onChange={(e) => setRenaming(e.target.value)} onBlur={() => setRenaming(null)} onKeyDown={(e) => e.key === "Escape" && setRenaming(null)}
          aria-label="Chat name" className="w-full rounded-md border border-neutral-400 bg-white px-2 py-1 text-[13px] outline-none" />
      </form>
    );
  }
  return (
    <div ref={ref} className={cn("group/row relative flex items-center rounded-lg", active ? "bg-neutral-200/80" : "hover:bg-neutral-200/50")}>
      <Link href={chatHref(c)} onClick={c.quick ? (e) => { if (e.metaKey || e.ctrlKey || e.shiftKey) return; e.preventDefault(); openChat(chatHref(c)); } : undefined}
        className="min-w-0 flex-1 px-2.5 py-1.5" title={c.project ? `${c.title} · ${c.project.name}` : c.title}>
        <span className="block truncate text-[13px] text-neutral-800">{c.title}</span>
        {collapsedPlace !== false && <span className="block truncate text-[11px] text-neutral-400">{chatPlace(c)}</span>}
      </Link>
      <button type="button" aria-label={`Options for ${c.title}`} onClick={() => setMenu((m) => !m)}
        className={cn("mr-1 rounded-md p-1 text-neutral-500 hover:bg-neutral-300/60 hover:text-ink", menu ? "opacity-100" : "opacity-0 group-hover/row:opacity-100 focus:opacity-100")}>
        <MoreHorizontal className="size-3.5" />
      </button>
      {menu && (
        <div className="rise absolute right-0 top-full z-40 mt-1 w-44 rounded-xl border border-line bg-white p-1 shadow-lg" role="menu">
          <button role="menuitem" onClick={() => { setMenu(false); change({ starred: !c.starred }); }} className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[13px] hover:bg-neutral-100">
            {c.starred ? <><StarOff className="size-3.5" /> Unstar</> : <><Star className="size-3.5" /> Star</>}
          </button>
          <button role="menuitem" onClick={() => { setMenu(false); setRenaming(c.title); }} className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[13px] hover:bg-neutral-100"><Pencil className="size-3.5" /> Rename</button>
          <button role="menuitem" onClick={remove} className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[13px] text-brand hover:bg-brand-soft"><Trash2 className="size-3.5" /> Delete</button>
        </div>
      )}
    </div>
  );
}

/** "New chat in a project": pick the project it belongs to (your most recent first). */
function NewChatMenu({ me, onClose }: { me?: Me; onClose: () => void }) {
  const projects = useApi<{ projects: ProjectLite[]; can_create: boolean }>("/api/personal/projects");
  const router = useRouter();
  const [q, setQ] = useState("");
  const list = (projects.data?.projects ?? []).filter((p) => p.name.toLowerCase().includes(q.trim().toLowerCase()));
  const go = (href: string) => { onClose(); router.push(href); };
  return (
    <div className="rise absolute left-2 right-2 top-full z-40 mt-1 rounded-xl border border-line bg-white p-1 shadow-lg" role="menu">
      <p className="px-2 pb-1 pt-1.5 text-[11px] font-medium uppercase tracking-wide text-neutral-400">New chat in</p>
      {(projects.data?.projects.length ?? 0) > 6 && (
        <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a project" aria-label="Find a project"
          className="mx-1 mb-1 w-[calc(100%-8px)] rounded-md border border-line px-2 py-1 text-[13px] outline-none focus:border-neutral-400" />
      )}
      <div className="max-h-64 overflow-y-auto">
        {list.map((p) => (
          <button key={p.id} role="menuitem" onClick={() => go(`/personal/${p.id}?new=1`)} className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[13px] hover:bg-neutral-100">
            <FolderOpen className="size-3.5 shrink-0 text-neutral-400" /><span className="truncate">{p.name}</span>
          </button>
        ))}
        {me?.team_role && <button role="menuitem" onClick={() => go("/personal/team")} className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[13px] hover:bg-neutral-100"><Users className="size-3.5 text-neutral-400" /> Team KB</button>}
        {projects.data && !projects.data.projects.length && <p className="px-2 py-2 text-[12.5px] text-muted">No project yet.</p>}
      </div>
      {projects.data?.can_create && (
        <button role="menuitem" onClick={() => go("/personal?create=1")} className="mt-1 flex w-full items-center gap-2 rounded-lg border-t border-line px-2 py-1.5 text-left text-[13px] text-neutral-600 hover:bg-neutral-100">
          <Plus className="size-3.5" /> New project
        </button>
      )}
    </div>
  );
}

/** The side menu. Collapses to icons (remembered in this browser). */
export function Rail({ me }: { me?: Me }) {
  const path = usePathname();
  const params = useSearchParams();
  const { recent, starred, loaded } = useChats();
  const [narrow, setNarrow] = useState(false);
  const [newOpen, setNewOpen] = useState(false);
  const openChat = useOpenChat();
  const newRef = useRef<HTMLDivElement>(null);
  // your choice if you made one; otherwise icons only on smaller screens, so the chat keeps its room
  useEffect(() => { const saved = localStorage.getItem("pk-rail"); setNarrow(window.innerWidth < 768 || (saved ? saved === "narrow" : window.innerWidth < 1360)); }, []);   // eslint-disable-line react-hooks/set-state-in-effect
  useEffect(() => {
    if (!newOpen) return;
    const h = (e: MouseEvent) => { if (newRef.current && !newRef.current.contains(e.target as Node)) setNewOpen(false); };
    window.addEventListener("mousedown", h);
    return () => window.removeEventListener("mousedown", h);
  }, [newOpen]);
  const toggle = () => setNarrow((n) => { localStorage.setItem("pk-rail", n ? "wide" : "narrow"); return !n; });
  useEffect(() => {                                           // ⌘. shows or hides the menu; N (off a project) opens New chat
    const t = () => setNarrow((n) => { localStorage.setItem("pk-rail", n ? "wide" : "narrow"); return !n; });
    const nc = () => openChat();
    window.addEventListener("pk:rail", t);
    window.addEventListener("pk:new-chat", nc);
    return () => { window.removeEventListener("pk:rail", t); window.removeEventListener("pk:new-chat", nc); };
  }, [openChat]);
  const openId = Number(params.get("chat") ?? 0);
  const isActive = (c: RailChat) => c.id === openId && (c.quick ? path === CHAT : c.team ? path === "/personal/team" : path === `/personal/${c.project_id}`);
  const groups = useMemo(() => {
    const out: [string, RailChat[]][] = [];
    for (const c of recent.filter((x) => !x.starred)) {
      const b = bucket(c.updated_at);
      const g = out.find(([k]) => k === b);
      if (g) g[1].push(c); else out.push([b, [c]]);
    }
    return out;
  }, [recent]);
  const nav = (href: string, label: string, Icon: typeof Search, on: boolean) => (
    <Link href={href} title={narrow ? label : undefined} className={cn("flex items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[13.5px] font-medium",
      on ? "bg-neutral-200/80 text-ink" : "text-neutral-700 hover:bg-neutral-200/50", narrow && "justify-center px-0")}>
      <Icon className="size-4 shrink-0" />{!narrow && label}
    </Link>
  );

  if (narrow) {
    return (
      <aside className="flex w-14 shrink-0 flex-col items-center gap-1 border-r border-line bg-[#f6f6f4] py-3">
        <button onClick={toggle} aria-label="Open the side menu" title="Open the side menu" className="rounded-lg p-2 text-neutral-500 hover:bg-neutral-200/60 hover:text-ink"><PanelLeftOpen className="size-4" /></button>
        <button onClick={() => openChat()} aria-label="New chat" title="New chat" className="mt-1 grid size-9 place-items-center rounded-full bg-brand text-white hover:bg-brand-dark"><Plus className="size-4" /></button>
        <button onClick={openSearch} aria-label="Search" title="Search (⌘K)" className="rounded-lg p-2 text-neutral-600 hover:bg-neutral-200/60 hover:text-ink"><Search className="size-4" /></button>
        <div className="w-full px-2">{nav("/personal", "Projects", FolderOpen, path === "/personal")}</div>
        <div className="w-full px-2">{nav("/personal/atlas", "Atlas", Waypoints, path === "/personal/atlas")}</div>
        {me?.team_role && <div className="w-full px-2">{nav("/personal/team", "Team KB", Users, path === "/personal/team")}</div>}
      </aside>
    );
  }
  return (
    <aside className="flex w-[264px] shrink-0 flex-col border-r border-line bg-[#f6f6f4]">
      <div className="flex items-center gap-1 px-3 pb-2 pt-3">
        <div className="relative flex-1" ref={newRef}>
          {/* New chat opens at once; the arrow beside it starts one inside a project instead */}
          <div className="flex w-full items-stretch rounded-xl border border-line bg-white text-[13.5px] font-medium shadow-[0_1px_2px_rgba(0,0,0,0.04)] hover:border-neutral-300">
            <button onClick={() => { setNewOpen(false); openChat(); }} className="flex min-w-0 flex-1 items-center gap-2 rounded-l-xl px-3 py-2 text-left hover:bg-neutral-50">
              <span className="grid size-5 place-items-center rounded-full bg-brand text-white"><Plus className="size-3.5" /></span> New chat
            </button>
            <button onClick={() => setNewOpen((o) => !o)} aria-expanded={newOpen} aria-label="New chat in a project" title="New chat in a project"
              className="rounded-r-xl border-l border-line px-2 text-neutral-400 hover:bg-neutral-50 hover:text-ink"><ChevronDown className="size-3.5" /></button>
          </div>
          {newOpen && <NewChatMenu me={me} onClose={() => setNewOpen(false)} />}
        </div>
        <button onClick={toggle} aria-label="Collapse the side menu" title="Collapse the side menu" className="rounded-lg p-2 text-neutral-500 hover:bg-neutral-200/60 hover:text-ink"><PanelLeftClose className="size-4" /></button>
      </div>
      <div className="px-3">
        <button onClick={openSearch} className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-left text-[13.5px] font-medium text-neutral-700 hover:bg-neutral-200/50">
          <Search className="size-4" /> Search <kbd className="ml-auto rounded border border-line bg-white px-1.5 text-[10.5px] font-medium text-neutral-500">⌘K</kbd>
        </button>
        {nav("/personal", "Projects", FolderOpen, path === "/personal")}
        {nav("/personal/atlas", "Atlas", Waypoints, path === "/personal/atlas")}
        {me?.team_role && nav("/personal/team", "Team KB", Users, path === "/personal/team")}
      </div>
      <div className="scroll-thin mt-3 min-h-0 flex-1 overflow-y-auto px-3 pb-4">
        {!!starred.length && (
          <section className="mb-4">
            <p className="flex items-center gap-1.5 px-2.5 pb-1 text-[11.5px] font-medium text-neutral-500"><Star className="size-3" /> Starred</p>
            {starred.map((c) => <ChatRow key={c.id} c={c} active={isActive(c)} />)}
          </section>
        )}
        {groups.map(([label, rows]) => (
          <section key={label} className="mb-4">
            <p className="px-2.5 pb-1 text-[11.5px] font-medium text-neutral-500">{label}</p>
            {rows.map((c) => <ChatRow key={c.id} c={c} active={isActive(c)} />)}
          </section>
        ))}
        {loaded && !recent.length && (
          <div className="mx-1 mt-2 rounded-xl border border-dashed border-neutral-300 px-3 py-5 text-center">
            <MessageSquare className="mx-auto size-4 text-neutral-400" />
            <p className="mt-1.5 text-[12.5px] text-muted">Your chats from every project show here.</p>
          </div>
        )}
      </div>
    </aside>
  );
}

/** ⌘K (or Ctrl+K, or /): find a project, a chat or a source. Arrow keys move, Enter opens, Esc closes. */
export function CommandPalette({ me }: { me?: Me }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [found, setFound] = useState<Found | null>(null);
  const [hi, setHi] = useState(0);
  const { recent } = useChats();
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      const typing = (e.target as HTMLElement).closest("input, textarea, [contenteditable]");
      if ((e.key === "k" && (e.metaKey || e.ctrlKey)) || (e.key === "/" && !typing)) { e.preventDefault(); setOpen((o) => !o); }
    };
    const o = () => setOpen(true);
    window.addEventListener("keydown", k);
    window.addEventListener("pk:search", o);
    return () => { window.removeEventListener("keydown", k); window.removeEventListener("pk:search", o); };
  }, []);
  useEffect(() => {
    if (!open) return;
    const term = q.trim();
    if (!term) { setFound(null); return; }                     // eslint-disable-line react-hooks/set-state-in-effect
    const t = setTimeout(() => { api<Found>(`/api/personal/search?q=${encodeURIComponent(term)}`).then(setFound).catch(() => setFound(null)); }, 160);
    return () => clearTimeout(t);
  }, [q, open]);
  const close = useCallback(() => { setOpen(false); setQ(""); setFound(null); setHi(0); }, []);

  type Item = { key: string; group: string; label: string; sub?: string; icon: typeof Search; href: string };
  const items: Item[] = useMemo(() => {
    if (!q.trim()) {
      return [
        ...recent.slice(0, 6).map((c) => ({ key: `c${c.id}`, group: "Recent chats", label: c.title, sub: chatPlace(c), icon: MessageSquare, href: chatHref(c) })),
        { key: "new-chat", group: "Go to", label: "New chat", icon: Plus, href: CHAT },
        { key: "go-projects", group: "Go to", label: "All projects", icon: FolderOpen, href: "/personal" },
        { key: "go-atlas", group: "Go to", label: "Atlas: your map of everything done in Claude", icon: Waypoints, href: "/personal/atlas" },
        ...(me?.team_role ? [{ key: "go-team", group: "Go to", label: "Team KB", icon: Users, href: "/personal/team" }] : []),
        { key: "new-project", group: "Go to", label: "New project", icon: Plus, href: "/personal?create=1" },
      ];
    }
    if (!found) return [];
    return [
      ...found.projects.map((p) => ({ key: `p${p.id}`, group: "Projects", label: p.name, sub: p.description, icon: FolderOpen, href: `/personal/${p.id}` })),
      ...found.chats.map((c) => ({ key: `c${c.id}`, group: "Chats", label: c.title, sub: [chatPlace(c), c.snippet].filter(Boolean).join(" · "), icon: MessageSquare, href: chatHref(c) })),
      ...found.sources.map((s) => ({ key: `s${s.id}`, group: "Sources", label: s.title, icon: s.kind === "note" ? NotebookPen : FileText, href: `/personal/${s.project.id}?source=${s.id}`,
        sub: [s.project.name, s.snippet].filter(Boolean).join(" · ") })),
    ];
  }, [q, found, recent, me]);
  const openChat = useOpenChat();
  const go = (it: Item) => { close(); if (it.href.startsWith(CHAT)) openChat(it.href); else router.push(it.href); };
  if (!open) return null;
  let last = "";
  return (
    <div className="fixed inset-0 z-[70] flex items-start justify-center bg-black/30 px-4 pt-[12vh] backdrop-blur-[1px]" onMouseDown={close}>
      <div role="dialog" aria-modal="true" aria-label="Search Personal KB" onMouseDown={(e) => e.stopPropagation()}
        className="rise w-full max-w-xl overflow-hidden rounded-2xl border border-line bg-white shadow-2xl">
        <div className="flex items-center gap-2.5 border-b border-line px-4">
          <Search className="size-4 shrink-0 text-neutral-400" />
          <input autoFocus value={q} onChange={(e) => { setQ(e.target.value); setHi(0); }} placeholder="Search projects, chats and sources"
            aria-label="Search projects, chats and sources" className="h-12 min-w-0 flex-1 bg-transparent text-[15px] outline-none placeholder:text-neutral-400"
            onKeyDown={(e) => {
              if (e.key === "Escape") close();
              else if (e.key === "ArrowDown") { e.preventDefault(); setHi((h) => Math.min(h + 1, items.length - 1)); }
              else if (e.key === "ArrowUp") { e.preventDefault(); setHi((h) => Math.max(h - 1, 0)); }
              else if (e.key === "Enter" && items[hi]) { e.preventDefault(); go(items[hi]); }
            }} />
          <button onClick={close} aria-label="Close" className="rounded-md p-1 text-neutral-400 hover:text-ink"><X className="size-4" /></button>
        </div>
        <div className="scroll-thin max-h-[56vh] overflow-y-auto p-1.5" role="listbox">
          {q.trim() && found && !items.length && <p className="px-3 py-8 text-center text-sm text-muted">Nothing matches “{q.trim()}”.</p>}
          {items.map((it, i) => {
            const head = it.group !== last ? it.group : null;
            last = it.group;
            return (
              <div key={it.key}>
                {head && <p className="px-2.5 pb-1 pt-2.5 text-[11px] font-medium uppercase tracking-wide text-neutral-400">{head}</p>}
                <button role="option" aria-selected={i === hi} onMouseEnter={() => setHi(i)} onClick={() => go(it)}
                  className={cn("flex w-full items-center gap-3 rounded-lg px-2.5 py-2 text-left", i === hi ? "bg-neutral-100" : "")}>
                  <span className="grid size-7 shrink-0 place-items-center rounded-md border border-line bg-white text-neutral-500"><it.icon className="size-3.5" /></span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[13.5px] text-ink">{it.label}</span>
                    {it.sub && <span className="block truncate text-[12px] text-muted">{it.sub}</span>}
                  </span>
                  {i === hi && <CornerDownLeft className="size-3.5 shrink-0 text-neutral-400" />}
                </button>
              </div>
            );
          })}
        </div>
        <div className="flex items-center gap-3 border-t border-line bg-subtle px-4 py-2 text-[11px] text-neutral-500">
          <span><kbd className="font-sans">↑↓</kbd> move</span><span><kbd className="font-sans">↵</kbd> open</span><span><kbd className="font-sans">esc</kbd> close</span>
          <span className="ml-auto flex items-center gap-1"><Lock className="size-3" /> Only what you can open</span>
        </div>
      </div>
    </div>
  );
}
