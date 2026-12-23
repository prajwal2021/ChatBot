"use client";
import { NoticeBell } from "@/components/notices";
import { ArrowLeft, BookOpenCheck, CalendarClock, ChevronDown, FolderKanban, Inbox, KeyRound, LayoutList, ListTodo, LogOut, MessageCircle, Orbit, Plus, Search, UsersRound } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { api, useApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { Meta, Project } from "@/lib/work";
import { ToastProvider, useToast } from "@/components/ui";
import { AskOrbit } from "./ask";
import { CreateIssue } from "./bits";

type Me = { name: string; is_admin: boolean; personal_kb: boolean; pk_only: boolean; orbit: boolean };

const NAV_ON = "bg-brand text-white";
const NAV_OFF = "text-neutral-300 hover:bg-white/10 hover:text-white";

type WorkCtx = { meta?: Meta; projects?: Project[]; reloadProjects: () => void; createIssue: (projectId?: number, preset?: Record<string, unknown>) => void; refreshKey: number };
const Ctx = createContext<WorkCtx>({ reloadProjects: () => {}, createIssue: () => {}, refreshKey: 0 });
/** Shared across the workspace: the fixed lists, your projects, and "create issue" from anywhere. */
export const useWork = () => useContext(Ctx);

export function WorkShell({ children }: { children: ReactNode }) {
  return <ToastProvider><Inner>{children}</Inner></ToastProvider>;
}

function Inner({ children }: { children: ReactNode }) {
  const path = usePathname();
  const router = useRouter();
  const toast = useToast();
  const { data: me } = useApi<Me>("/api/me");
  const { data: meta } = useApi<Meta>("/api/work/meta");
  const projects = useApi<Project[]>("/api/work/projects");
  const ov = useApi<{ inbox_waiting: number }>("/api/orbit/overview", 30000);
  const [creating, setCreating] = useState<{ projectId?: number; preset?: Record<string, unknown> } | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [meOpen, setMeOpen] = useState(false);
  const meRef = useRef<HTMLDivElement>(null);
  const [find, setFind] = useState("");
  useEffect(() => { if (me && !me.orbit) router.replace(me.pk_only ? "/personal" : "/"); }, [me, router]);   // not theirs (a KB owner)

  useEffect(() => {
    const h = (e: MouseEvent) => { if (meRef.current && !meRef.current.contains(e.target as Node)) setMeOpen(false); };
    const k = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.closest("input, textarea, select, [contenteditable]")) return;
      if (e.key === "c" && !e.metaKey && !e.ctrlKey) { e.preventDefault(); setCreating({}); }      // "c" creates an issue, as in Jira
    };
    window.addEventListener("mousedown", h);
    window.addEventListener("keydown", k);
    return () => { window.removeEventListener("mousedown", h); window.removeEventListener("keydown", k); };
  }, []);

  const logout = async () => {
    try { await api("/api/logout", { body: {} }); } catch { /* already signed out */ }
    router.replace("/login");
  };
  const item = (href: string, label: string, Icon: typeof Orbit, opts: { exact?: boolean; count?: number } = {}) => {
    const active = opts.exact ? path === href : path === href || path.startsWith(href + "/");
    return (
      <Link key={href} href={href} className={cn("mb-0.5 flex h-8 items-center gap-2.5 rounded-lg px-2.5 text-[13px] font-medium transition-colors", active ? NAV_ON : NAV_OFF)}>
        <Icon className="size-4" strokeWidth={1.8} />
        <span className="flex-1">{label}</span>
        {!!opts.count && <span className={cn("rounded-full px-1.5 py-px text-[11px] font-semibold tabular-nums", active ? "bg-white text-brand" : "bg-brand text-white")}>{opts.count}</span>}
      </Link>
    );
  };
  const live = (projects.data ?? []).filter((p) => p.status !== "archived");

  return (
    <Ctx.Provider value={{ meta, projects: projects.data, reloadProjects: projects.reload, refreshKey,
      createIssue: (projectId, preset) => setCreating({ projectId, preset }) }}>
      <div className="flex h-full">
        <aside className="flex w-[244px] shrink-0 flex-col bg-[#161616] text-neutral-300">
          <Link href="/work" className="flex items-center gap-2.5 px-4 pb-3 pt-4">
            <div className="flex size-7 items-center justify-center rounded-lg bg-brand text-white"><Orbit className="size-4" /></div>
            <span className="text-[15px] font-semibold tracking-tight text-white">Orbit <span className="font-normal text-neutral-400">&amp; Worklog</span></span>
          </Link>
          <div className="px-3 pb-1">
            <form onSubmit={(e) => { e.preventDefault(); if (find.trim()) router.push(`/work/issues?q=${encodeURIComponent(find.trim())}`); }} className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-neutral-500" />
              <input value={find} onChange={(e) => setFind(e.target.value)} placeholder="Find an issue or KBC-12"
                className="h-8 w-full rounded-lg border border-white/10 bg-white/5 pl-8 pr-2 text-[13px] text-white outline-none placeholder:text-neutral-500 focus:border-white/30" />
            </form>
            <button onClick={() => setCreating({})} className="mt-2 flex h-8 w-full items-center justify-center gap-1.5 rounded-lg bg-brand text-[13px] font-medium text-white hover:bg-brand-dark">
              <Plus className="size-4" /> Create issue <kbd className="ml-1 rounded bg-white/20 px-1 text-[10px]">C</kbd>
            </button>
          </div>
          <nav className="scroll-thin flex-1 overflow-y-auto px-3 pb-3">
            <div className="mt-3">
              <div className="px-2.5 pb-1 text-[11px] font-medium uppercase tracking-wider text-neutral-500">Orbit</div>
              {item("/work", "Overview", Orbit, { exact: true })}
              {item("/work/chat", "Chat", MessageCircle)}
              {item("/work/inbox", "From Claude", Inbox, { count: ov.data?.inbox_waiting })}
              {item("/work/connect", "Connect Claude", KeyRound)}
            </div>
            <div className="mt-3">
              <div className="px-2.5 pb-1 text-[11px] font-medium uppercase tracking-wider text-neutral-500">Worklog</div>
              {item("/work/my", "My work", ListTodo)}
              {item("/work/issues", "Issues", LayoutList)}
              {item("/work/timesheet", "Timesheet", CalendarClock)}
              {item("/work/team", "Team", UsersRound)}
              {item("/work/projects", "Projects", FolderKanban, { exact: true })}
            </div>
            {!!live.length && (
              <div className="mt-3">
                <div className="px-2.5 pb-1 text-[11px] font-medium uppercase tracking-wider text-neutral-500">Your projects</div>
                {live.slice(0, 12).map((p) => {
                  const href = `/work/p/${p.key}`;
                  const active = path === href || path.startsWith(href + "/");
                  return (
                    <Link key={p.id} href={href} className={cn("mb-0.5 flex h-8 items-center gap-2.5 rounded-lg px-2.5 text-[13px] font-medium", active ? NAV_ON : NAV_OFF)}>
                      <span className="grid size-5 shrink-0 place-items-center rounded text-[9px] font-bold text-white" style={{ background: p.color }}>{p.key.slice(0, 2)}</span>
                      <span className="min-w-0 flex-1 truncate">{p.name}</span>
                    </Link>
                  );
                })}
              </div>
            )}
          </nav>
          {!me?.pk_only && (
            <Link href="/" className={cn("mx-3 mb-2 flex h-8 items-center gap-2.5 rounded-lg px-2.5 text-[13px] font-medium", NAV_OFF)}>
              <ArrowLeft className="size-4" strokeWidth={1.8} /> <BookOpenCheck className="size-4" strokeWidth={1.8} /> KB Curation
            </Link>
          )}
          <NoticeBell className="mx-3 mb-2" />
          <div className="relative border-t border-white/10 p-3" ref={meRef}>
            {meOpen && (
              <div className="rise absolute bottom-full left-3 right-3 z-30 mb-1 rounded-xl border border-line bg-white p-1 text-ink shadow-lg">
                <button onClick={logout} className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[13px] hover:bg-neutral-100"><LogOut className="size-3.5" /> Log out</button>
              </div>
            )}
            <button onClick={() => setMeOpen((o) => !o)} className="flex h-9 w-full items-center gap-2.5 rounded-lg px-2.5 text-left text-[13px] text-white hover:bg-white/10">
              <span className="grid size-6 place-items-center rounded-full bg-white/10 text-[11px] font-semibold">{me?.name?.charAt(0)}</span>
              <span className="min-w-0 flex-1 truncate font-medium">{me?.name}</span>
              <ChevronDown className="size-3.5 text-neutral-400" />
            </button>
          </div>
        </aside>
        <main className="scroll-thin min-w-0 flex-1 overflow-y-auto bg-white">{children}</main>
        <AskOrbit />
        {creating && (
          <CreateIssue projectId={creating.projectId} preset={creating.preset} onClose={() => setCreating(null)}
            onDone={(key) => { setCreating(null); setRefreshKey((k) => k + 1); projects.reload(); toast(`${key} created`); }} />
        )}
      </div>
    </Ctx.Provider>
  );
}
