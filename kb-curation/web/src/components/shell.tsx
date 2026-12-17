"use client";
import { NoticeBell } from "@/components/notices";
import { BookOpenCheck, ChartColumn, Check, ChevronDown, ChevronsUpDown, GitCompareArrows, Globe, History, Info, Link2, ListChecks, LogOut, Plus, Rocket, Settings, UserRound, Users, Bot as BotIcon, ExternalLink, LayoutDashboard, LayoutGrid, LifeBuoy, Lock, MessagesSquare, Orbit, Radar, ShieldCheck, Waypoints, Search, Phone, MessageSquareText } from "lucide-react";
import Link from "next/link";
import { useParams, usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { api, useApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import { Button, inputCls, Label, Modal, useToast } from "./ui";
import { TryChatProvider } from "./try-chat";

type Bot = { key: string; name: string; description: string; waiting: number; sn_waiting?: number; cb_waiting?: number; sn_unreleased?: number; cb_unpublished?: number; direct_feed?: boolean; whole?: boolean; support_on?: boolean; fb_open?: number };

const NAV: { group?: string; items: { href: string; label: string; icon: typeof Globe; badge?: "web" | "sn" | "cb" | "rel" | "pub" | "fb"; exact?: boolean; admin?: boolean; whole?: boolean }[] }[] = [
  // Previous architecture, hidden for now:
  /*
  { items: [{ href: "", label: "Overview", icon: LayoutDashboard }] },
  { group: "Collect", items: [
    { href: "/sources", label: "Sources", icon: Globe },
    { href: "/pages", label: "Pages", icon: Files },
    { href: "/changes", label: "Changes", icon: GitCompareArrows },
  ] },
  { group: "Curate", items: [
    { href: "/scope", label: "Ryan's KB", icon: Target },
    { href: "/review", label: "Review", icon: ListChecks, badge: "web" },
    { href: "/publish", label: "Publish", icon: Rocket },
  ] },
  { group: "Deliver", items: [
    { href: "/kb", label: "Knowledge base", icon: BookOpenCheck },
    { href: "/document", label: "Document", icon: FileText },
  ] },
  */
  { items: [
    { href: "/home", label: "Home", icon: LayoutDashboard },
    { href: "/servicenow", label: "To do", icon: ListChecks, badge: "sn", exact: true },
    { href: "/servicenow/kb", label: "Knowledge base", icon: BookOpenCheck },
    { href: "/map", label: "Knowledge Map", icon: Waypoints },
    { href: "/servicenow/web-pages", label: "Web pages", icon: Globe },
    { href: "/servicenow/changes", label: "Page changes", icon: GitCompareArrows },
    { href: "/servicenow/publish", label: "Release", icon: Rocket, badge: "rel", admin: true },
    { href: "/history", label: "History", icon: History },
    { href: "/feedback", label: "Feedback", icon: MessagesSquare, badge: "fb" },
    { href: "/support-site", label: "Support site", icon: LifeBuoy },
    { href: "/servicenow/insights", label: "Insights", icon: ChartColumn },
    { href: "/signal", label: "Signal", icon: Radar, whole: true },
  ] },
  // The chatbot's own knowledge base, fed by articles published above
  { group: "Chatbot", items: [
    { href: "/chatbot", label: "Chatbot KB", icon: BotIcon, exact: true },
    { href: "/chatbot/review", label: "Review", icon: ListChecks, badge: "cb" },
    { href: "/chatbot/links", label: "Categories and links", icon: Link2 },
    { href: "/chatbot/checks", label: "Release check", icon: ShieldCheck, badge: "pub" },   // first step of publishing
    { href: "/chatbot/publish", label: "Publish", icon: Rocket },
    { href: "/chatbot/web", label: "Web chatbot", icon: MessageSquareText },
    { href: "/chatbot/voice", label: "Voice agent", icon: Phone, admin: true },
  ] },
];

const NAV_ON = "bg-brand text-white";                          // the page you're on, in TTU scarlet
const NAV_OFF = "text-neutral-300 hover:bg-white/10 hover:text-white";

export function useBot(): string {
  return useParams<{ bot: string }>().bot;
}

export function Shell({ children }: { children: ReactNode }) {
  const bot = useBot();
  const path = usePathname();
  const router = useRouter();
  const toast = useToast();
  const { data: bots, reload } = useApi<Bot[]>("/api/chatbots", 8000);
  const [open, setOpen] = useState(false);
  const [adding, setAdding] = useState(false);
  const [meOpen, setMeOpen] = useState(false);
  const meMenu = useRef<HTMLDivElement>(null);
  const { data: me } = useApi<{ name: string; is_admin: boolean; personal_kb: boolean; pk_only: boolean }>("/api/me");
  const menu = useRef<HTMLDivElement>(null);
  const current = bots?.find((b) => b.key === bot);

  const logout = async () => {
    try { await api("/api/logout", { body: {} }); } catch { /* signed out already: still go to the login page */ }
    router.replace("/login");
  };
  useEffect(() => {
    const h = (e: MouseEvent) => {
      if (menu.current && !menu.current.contains(e.target as Node)) setOpen(false);
      if (meMenu.current && !meMenu.current.contains(e.target as Node)) setMeOpen(false);
    };
    window.addEventListener("mousedown", h);
    return () => window.removeEventListener("mousedown", h);
  }, []);

  return (
    <div className="flex h-full">
      <aside className="flex w-[244px] shrink-0 flex-col bg-[#161616] text-neutral-300">
        <Link href="/" title="All knowledge bases" className="flex items-center gap-2.5 px-4 pb-3 pt-4">
          <div className="flex size-7 items-center justify-center rounded-lg bg-brand text-white"><BookOpenCheck className="size-4" /></div>
          <span className="text-[15px] font-semibold tracking-tight text-white">KB Curation</span>
        </Link>

        <div className="relative px-3 pb-2" ref={menu}>
          <button onClick={() => setOpen((o) => !o)} className="flex w-full items-center gap-2.5 rounded-xl border border-white/10 bg-white/5 px-2.5 py-2 text-left text-white hover:border-white/25">
            <span className="flex size-7 shrink-0 items-center justify-center rounded-lg bg-white/10 text-xs font-semibold">{(current?.name ?? bot).replace(/^TTU /, "").replace(/[^A-Za-z0-9]/g, "").slice(0, 2).toUpperCase()}</span>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-[13px] font-medium">{current?.name ?? bot}</span>
              <span className="block text-[11px] text-neutral-400">Knowledge base</span>
            </span>
            <ChevronsUpDown className="size-3.5 text-neutral-500" />
          </button>
          {open && (
            <div className="rise absolute left-3 right-3 top-full z-30 mt-1 rounded-xl border border-line bg-white p-1 text-ink shadow-lg">
              <button onClick={() => { setOpen(false); router.push("/"); }} className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[13px] font-medium hover:bg-neutral-100">
                <LayoutGrid className="size-3.5" /> All knowledge bases
              </button>
              <button onClick={() => { setOpen(false); router.push("/map"); }} className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[13px] font-medium hover:bg-neutral-100">
                <Waypoints className="size-3.5" /> Knowledge Map, all together
              </button>
              <div className="my-1 border-t border-line" />
              {bots?.map((b) => (
                <button key={b.key} onClick={() => { setOpen(false); router.push(`/${b.key}/home`); }} className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[13px] hover:bg-neutral-100">
                  <span className="flex-1 truncate font-medium">{b.name}</span>
                  {!!b.sn_waiting && <span className="text-xs tabular-nums text-muted">{b.sn_waiting}</span>}
                  {b.key === bot && <Check className="size-3.5" />}
                </button>
              ))}
              {me?.is_admin && <>
                <div className="my-1 border-t border-line" />
                <button onClick={() => { setOpen(false); setAdding(true); }} className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[13px] text-neutral-600 hover:bg-neutral-100">
                  <Plus className="size-3.5" /> New knowledge base
                </button>
              </>}
            </div>
          )}
        </div>

        <form className="relative px-3 pb-1" onSubmit={(e) => { e.preventDefault(); const q = new FormData(e.currentTarget).get("q")?.toString().trim(); if (q) router.push(`/search?q=${encodeURIComponent(q)}&from=${encodeURIComponent(path)}`); }}>
          <Search className="pointer-events-none absolute left-5.5 top-[9px] size-3.5 text-neutral-500" />
          <input name="q" aria-label="Search everything" placeholder="Search everything" className="h-8 w-full rounded-lg border border-white/10 bg-white/5 pl-8 pr-2 text-[13px] text-white placeholder:text-neutral-500 outline-none focus:border-white/30" />
        </form>

        <nav className="scroll-thin flex-1 overflow-y-auto px-3 pb-3">
          {/* a chatbot that reads the release itself still shows its chatbot KB, without the review and publish steps */}
          {/* the chatbot KB spans every category, so someone limited to a few categories does not get its menu */}
          {NAV.filter((g) => g.group !== "Chatbot" || current?.whole !== false).map((g) => (g.group === "Chatbot" && current?.direct_feed ? { ...g, items: g.items.filter((it) => ["/chatbot", "/chatbot/web", "/chatbot/voice"].includes(it.href)) } : g)).map((g, gi) => (
            <div key={gi} className="mt-3">
              {g.group && <div className="px-2.5 pb-1 text-[11px] font-medium uppercase tracking-wider text-neutral-500">{g.group}</div>}
              {g.items.filter((it) => (!it.admin || me?.is_admin) && (!it.whole || current?.whole !== false)).map((it) => {
                const href = `/${bot}${it.href}`;
                const active = it.href === "" || it.exact ? path === href : path.startsWith(href);
                const count = it.badge === "web" ? current?.waiting : it.badge === "sn" ? current?.sn_waiting : it.badge === "cb" ? current?.cb_waiting
                  : it.badge === "rel" ? current?.sn_unreleased : it.badge === "pub" ? current?.cb_unpublished : it.badge === "fb" ? current?.fb_open : 0;
                const ready = it.badge === "rel" || it.badge === "pub";   // approved and waiting to go out: blue, not the scarlet "needs a decision"
                return (
                  <Link key={it.href} href={href} className={cn("mb-0.5 flex h-8 items-center gap-2.5 rounded-lg px-2.5 text-[13px] font-medium transition-colors", active ? NAV_ON : NAV_OFF)}>
                    <it.icon className="size-4" strokeWidth={1.8} />
                    <span className="flex-1">{it.label}</span>
                    {!!count && <span title={ready ? "Approved, not sent out yet" : "Waiting for a decision"} className={cn("rounded-full px-1.5 py-px text-[11px] font-semibold tabular-nums", active ? "bg-white text-brand" : ready ? "bg-sky-400/90 text-[#0b1f33]" : "bg-brand text-white")}>{count > 999 ? "999+" : count}</span>}
                  </Link>
                );
              })}
            </div>
          ))}
          {me?.is_admin && (
            <Link href={`/${bot}/users`} className={cn("mb-0.5 flex h-8 items-center gap-2.5 rounded-lg px-2.5 text-[13px] font-medium transition-colors", path.startsWith(`/${bot}/users`) ? NAV_ON : NAV_OFF)}>
              <Users className="size-4" strokeWidth={1.8} /> Users
            </Link>
          )}
        </nav>

        {me?.personal_kb && (
          <Link href="/work" className={cn("mx-3 mb-0.5 flex h-8 items-center gap-2.5 rounded-lg px-2.5 text-[13px] font-medium", NAV_OFF)}>
            <Orbit className="size-4" strokeWidth={1.8} /> Orbit &amp; Worklog
          </Link>
        )}
        {me?.personal_kb && (
          <Link href="/personal" className={cn("mx-3 mb-0.5 flex h-8 items-center gap-2.5 rounded-lg px-2.5 text-[13px] font-medium", NAV_OFF)}>
            <Lock className="size-4" strokeWidth={1.8} /> Personal KB
          </Link>
        )}
        {current?.support_on && (
          <Link href={`/support/${bot}`} target="_blank" className={cn("mx-3 mb-0.5 flex h-8 items-center gap-2.5 rounded-lg px-2.5 text-[13px] font-medium", NAV_OFF)}>
            <ExternalLink className="size-4" strokeWidth={1.8} /> Open the support site
          </Link>
        )}
        <NoticeBell className="mx-3 mb-0.5" />
        <Link href={`/${bot}/servicenow/how-it-works`} className={cn("mx-3 mb-2 flex h-8 items-center gap-2.5 rounded-lg px-2.5 text-[13px] font-medium", path.endsWith("/how-it-works") ? NAV_ON : NAV_OFF)}>
          <Info className="size-4" strokeWidth={1.8} /> How it works
        </Link>

        <div className="relative border-t border-white/10 p-3" ref={meMenu}>
          {meOpen && (
            <div className="rise absolute bottom-full left-3 right-3 z-30 mb-1 rounded-xl border border-line bg-white p-1 text-ink shadow-lg">
              <Link href={`/${bot}/settings`} onClick={() => setMeOpen(false)} className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-[13px] hover:bg-neutral-100">
                <Settings className="size-3.5" /> Settings
              </Link>
              <button onClick={logout} className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[13px] hover:bg-neutral-100">
                <LogOut className="size-3.5" /> Log out
              </button>
            </div>
          )}
          <button onClick={() => setMeOpen((o) => !o)} aria-expanded={meOpen} className={cn("flex h-9 w-full items-center gap-2.5 rounded-lg px-2.5 text-left text-[13px] text-white hover:bg-white/10", path.endsWith("/settings") && "bg-white/10")}>
            <span className="flex size-6 items-center justify-center rounded-full bg-white/10 text-neutral-300"><UserRound className="size-3.5" /></span>
            <span className="min-w-0 flex-1 truncate font-medium">{me?.name}</span>
            <ChevronDown className="size-3.5 text-neutral-400" />
          </button>
        </div>
      </aside>

      {/* one Try in chatbot widget for every page of this KB, so it stays open while people move around */}
      <TryChatProvider bot={bot}>
        <main className="scroll-thin min-w-0 flex-1 overflow-y-auto">{children}</main>
      </TryChatProvider>

      {adding && <NewBot onClose={() => setAdding(false)} onDone={(k, chatbot) => { setAdding(false); reload(); router.push(chatbot ? `/${k}/chatbot/web` : `/${k}/servicenow`); toast("Knowledge base created."); }} />}
    </div>
  );
}

type CopyCat = { id: number; path: string; depth: number; total: number; published: number };

/** A new knowledge base: empty, or started from a category of another one (its articles, sub-categories and web pages).
 *  Then, if asked, straight on to setting up the chatbot that answers from it. */
/** The "New knowledge base" form: in the knowledge base switcher and on the all-knowledge-bases home, for admins. */
export function NewBot({ onClose, onDone }: { onClose: () => void; onDone: (key: string, chatbot: boolean) => void }) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [direct, setDirect] = useState(true);
  const [from, setFrom] = useState("");
  const [cat, setCat] = useState("");
  const [chatbot, setChatbot] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const { data: bots } = useApi<Bot[]>("/api/chatbots");
  const cats = useApi<{ categories: CopyCat[] }>(from ? `/api/chatbots/${from}/servicenow/categories` : null);
  const save = async () => {
    setBusy(true);
    setErr("");
    try {
      const r = await api<{ key: string }>("/api/chatbots", {
        body: { name, description, urls: [], direct_feed: direct, copy_from: from && cat ? from : "", copy_category_id: from && cat ? Number(cat) : null },
      });
      onDone(r.key, chatbot);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title="New knowledge base" width="max-w-lg" onClose={onClose}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} disabled={!name.trim() || (!!from && !cat)} onClick={save}>Create knowledge base</Button></>}>
      <p className="mb-4 text-sm text-muted">Each knowledge base has its own articles, To do list and releases, and can have a chatbot that answers from it.</p>
      <Label>Name</Label>
      <input autoFocus className={inputCls} placeholder="e.g. Career Learning Academy" value={name} onChange={(e) => setName(e.target.value)} />
      <div className="mt-3"><Label>Description <span className="font-normal text-muted">(optional)</span></Label></div>
      <input className={inputCls} placeholder="What it is about, in one line" value={description} onChange={(e) => setDescription(e.target.value)} />
      <div className="mt-3"><Label>Start from <span className="font-normal text-muted">(optional)</span></Label></div>
      <div className="space-y-2">
        <select aria-label="Knowledge base to start from" className={inputCls} value={from} onChange={(e) => { setFrom(e.target.value); setCat(""); }}>
          <option value="">Empty</option>
          {bots?.filter((b) => b.whole).map((b) => <option key={b.key} value={b.key}>{b.name}</option>)}
        </select>
        {from && (
          <select aria-label="Category to copy" className={inputCls} value={cat} onChange={(e) => setCat(e.target.value)}>
            <option value="">{cats.data ? "Choose a category…" : "Loading…"}</option>
            {cats.data?.categories.map((c) => <option key={c.id} value={c.id}>{"\u00a0\u00a0".repeat(c.depth)}{c.path.split(" > ").pop()} ({c.published} published)</option>)}
          </select>
        )}
      </div>
      {from && <p className="mt-1 text-xs text-muted">The category is copied with its articles, sub-categories and watched web pages, as they are now. The original stays as it is.</p>}
      <div className="mt-3"><Label>Its chatbot answers from</Label></div>
      <div className="space-y-1.5 text-[13px]">
        <label className="flex cursor-pointer items-start gap-2"><input type="radio" className="mt-0.5" checked={direct} onChange={() => setDirect(true)} />
          <span><b>Each release</b> <span className="text-muted">— every published article that isn&apos;t Internal only. Simplest.</span></span></label>
        <label className="flex cursor-pointer items-start gap-2"><input type="radio" className="mt-0.5" checked={!direct} onChange={() => setDirect(false)} />
          <span><b>Its own chatbot KB</b> <span className="text-muted">— a shorter copy reviewed in Chatbot review, as for TTU Online and K-12.</span></span></label>
      </div>
      <label className="mt-4 flex cursor-pointer items-center gap-2 text-[13px]">
        <input type="checkbox" checked={chatbot} onChange={(e) => setChatbot(e.target.checked)} /> Set up its chatbot next
      </label>
      {err && <p className="mt-3 text-sm text-orange-600">{err}</p>}
    </Modal>
  );
}
