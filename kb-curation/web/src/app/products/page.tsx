"use client";
import { ArrowRight, ArrowUpRight, AudioLines, BarChart3, BookOpenCheck, Bot, Check, ClipboardList, Compass, FlaskConical, GraduationCap, KeyRound, Lock, LogIn, LogOut, Mail,
  MessageSquareText, Orbit, PhoneCall, Radar, Route, ShieldCheck, Users, Waypoints, X, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { API } from "@/lib/api";
import { initials, ROLE_LABEL, type Me } from "@/lib/me";
import { cn } from "@/lib/utils";

/* The public front door to every product: no sign-in to look. Each card opens its product with the sign-in already
   saved in this browser; without one it goes to sign-in first and on to the product; with one that has no access it
   says whom to ask. /api/me is read with a plain fetch, never api(), which would send a signed-out visitor to /login. */

const CONTACT = "prajsrin@ttu.edu";

type Group = "Knowledge" | "Assistants" | "Quality" | "Your work" | "Data and outreach";
const GROUPS: Group[] = ["Knowledge", "Assistants", "Quality", "Your work", "Data and outreach"];

type Product = {
  id: string; name: string; tagline: string; points: string[]; icon: LucideIcon; tint: string; group: Group;
  shot?: string;                      // a screenshot in /public/shots; without one the card shows its icon on a tint
  // Inside this app or signed in through it: where it opens ("/…"), and what /api/me says this person may open
  href?: (me: Me) => string;
  external?: boolean;                 // another app on this site that uses this sign-in: full page load, returns with ?back=
  can?: (me: Me) => boolean;
  // An app of its own, with its own sign-in: just a link, opened in a new tab
  url?: string;
  service?: string;                   // no screen of its own: what it runs behind
  more?: string;                      // a page about the product, for anyone
};

const firstWhole = (me: Me) => me.kbs.find((k) => k.whole)?.key;
const SHOTS = `${process.env.NEXT_PUBLIC_BASE_PATH ?? ""}/shots`;

/* Everything built for TTU Online, on tosmonline0001. The first group of fields opens inside this app with this
   sign-in; products with `url` are apps of their own. */
const PRODUCTS: Product[] = [
  { id: "kb", name: "KB Curation", group: "Knowledge", icon: BookOpenCheck, tint: "bg-brand", shot: "kb-curation.jpg",
    tagline: "Keeps every chatbot's knowledge base accurate and current.",
    points: ["Watches the TTU pages each article comes from", "AI drafts the edits; a reviewer approves", "Releases and publishes to the live chatbots"],
    href: () => "/", can: (me) => me.is_admin || me.kbs.length > 0 },
  { id: "signal", name: "Signal", group: "Knowledge", icon: Radar, tint: "bg-amber-500", shot: "signal.jpg",
    tagline: "What people asked that the assistants couldn't answer.",
    points: ["Missed questions grouped by topic", "Links each gap to the article that should cover it", "Shows when a fix really worked"],
    href: (me) => `/${firstWhole(me) ?? me.kbs[0]?.key}/signal`, can: (me) => me.is_admin || !!firstWhole(me) },
  { id: "chatbots", name: "Student chatbots", group: "Assistants", icon: MessageSquareText, tint: "bg-rose-600", shot: "chatbots.jpg", url: "/chatbot/",
    tagline: "The web assistants for TTU Online, K-12, Canvas and the Career Learning Academy.",
    points: ["Answer only from the curated knowledge base", "Hand off to a person when they can't help", "Every answer is traced and judged"] },
  { id: "numen", name: "Numen", group: "Assistants", icon: PhoneCall, tint: "bg-neutral-800", shot: "numen.jpg", url: "/numen",
    tagline: "Voice agents for the phone lines, built and run in-house.",
    points: ["Create an agent, attach a knowledge base, assign a number", "Transcripts, lookups and transfers for every call", "Call flows edited as a graph"] },
  { id: "cla-kb", name: "CLA knowledge service", group: "Assistants", icon: AudioLines, tint: "bg-teal-600", service: "Runs behind the Career Learning Academy phone agent",
    tagline: "Search and answers for the Career Learning Academy voice agent.",
    points: ["Its own knowledge base and vector search", "Answers a caller's question in one request", "No screen of its own"] },
  { id: "agentscope", name: "AgentScope", group: "Quality", icon: FlaskConical, tint: "bg-violet-600", external: true, shot: "agentscope.jpg",
    tagline: "Judges every chatbot and phone-agent answer.",
    points: ["Flags hallucinations and policy misses", "Scores chat and voice side by side", "Feeds Signal with every gap"],
    href: () => "/agentscope/", can: (me) => me.is_admin || me.agentscope },
  { id: "compass", name: "Compass", group: "Quality", icon: Compass, tint: "bg-emerald-700", shot: "compass.jpg", url: "/compass",
    tagline: "Website compliance scanning and accessibility reporting.",
    points: ["Scans whole sites on a schedule", "Reports each issue with where it is", "An operations console for models, spend and backups"] },
  { id: "personal", name: "Personal KB", group: "Your work", icon: Lock, tint: "bg-ink", shot: "personal-kb.jpg",
    tagline: "Your own files and notes, with an assistant that answers from them.",
    points: ["New chat opens at once, across every project", "Upload PDFs, Word files and notes; private or shared", "Answers cite the exact passage"],
    href: () => "/personal", can: (me) => me.personal_kb, more: "/products/personal-kb" },
  { id: "atlas", name: "Atlas", group: "Your work", icon: Waypoints, tint: "bg-indigo-600", shot: "atlas.jpg",
    tagline: "Everything you did in Claude, as one map and one memory.",
    points: ["Keeps every Claude conversation whole", "Decisions, tasks and open questions, each with its quote", "Claude and your chat pick up where you left off"],
    href: () => "/personal/atlas", can: (me) => me.personal_kb },
  { id: "team", name: "Team KB", group: "Your work", icon: Users, tint: "bg-sky-600",
    tagline: "Ask about what everyone on the dev team is working on.",
    points: ["Searches the team's Personal KB projects", "Ask about one person, a role or everyone", "Private to whoever asks"],
    href: () => "/personal/team", can: (me) => !!me.team_role },
  { id: "orbit", name: "Orbit & Worklog", group: "Your work", icon: Orbit, tint: "bg-emerald-600", shot: "orbit.jpg",
    tagline: "Projects, sprints and issues, with a live map of who is on what.",
    points: ["Boards, backlog and sprints like Jira", "Fills itself from your Claude sessions", "Timesheets and reports"],
    href: () => "/work", can: (me) => me.orbit },
  { id: "skills", name: "Texas Skills & Pathfinder", group: "Data and outreach", icon: Route, tint: "bg-blue-700", shot: "texas-skills.jpg", url: "/texas-skills",
    tagline: "The skills and jobs that matter across Texas, with a career advisor.",
    points: ["Built from O*NET, BLS and Texas Workforce Commission data", "Occupations, wages and ten-year projections", "Pathfinder suggests career pathways"] },
  { id: "flumen", name: "CampusCE Analytics", group: "Data and outreach", icon: BarChart3, tint: "bg-red-700", shot: "flumen.jpg", url: "/flumen",
    tagline: "Courses, learners and progress in one place.",
    points: ["Enrollment and completion reporting", "Program reporting for the CampusCE team", "Also known as Flumen"] },
  { id: "glumen", name: "Glumen", group: "Data and outreach", icon: GraduationCap, tint: "bg-red-800", shot: "glumen.jpg", url: "/glumen",
    tagline: "Guides, documents and videos, made with AI help and shared by link.",
    points: ["Step-by-step guides and recordings", "Share with a link, with an audit trail", "Accounts by invitation"] },
  { id: "rfi", name: "RFI", group: "Data and outreach", icon: ClipboardList, tint: "bg-green-800", shot: "rfi.jpg", url: "/rfi",
    tagline: "Every request for information, from form to Call Center, in one place.",
    points: ["Build forms and follow every response", "Queues, callbacks and hand-offs", "Live dashboards for every form"] },
  { id: "sms", name: "Bulk SMS", group: "Data and outreach", icon: Bot, tint: "bg-orange-600", url: "/sms/",
    tagline: "Text messages to many people at once.",
    points: ["Runs on tosmonline0002", "Reached from this site at /sms"] },
];

type Session = { state: "loading" } | { state: "out" } | { state: "in"; me: Me } | { state: "offline" };

export default function ProductsPage() {
  const router = useRouter();
  const [s, setS] = useState<Session>({ state: "loading" });
  const [denied, setDenied] = useState<Product | null>(null);

  const [group, setGroup] = useState<Group | "All">("All");

  const go = (p: Product, me: Me) => {
    if (!p.href || !p.can) return;
    if (!p.can(me)) return setDenied(p);
    const to = p.href(me);
    if (p.external) window.location.href = to;
    else router.push(to);
  };

  useEffect(() => {
    fetch(`${API}/api/me`, { credentials: "include", cache: "no-store" })
      .then(async (r) => {
        if (!r.ok) return setS({ state: "out" });
        const me: Me = await r.json();
        setS({ state: "in", me });
        // back from signing in for one product: open it now (or say why not)
        const want = PRODUCTS.find((p) => p.href && p.id === new URLSearchParams(window.location.search).get("open"));
        if (want) {
          window.history.replaceState(null, "", window.location.pathname);
          go(want, me);
        }
      })
      .catch(() => setS({ state: "offline" }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const open = (p: Product) => {
    if (p.url) return void window.open(p.url, "_blank", "noopener");     // an app of its own, with its own sign-in
    if (!p.href) return;
    if (s.state === "in") return go(p, s.me);
    // not signed in: sign in first, then back here to open it, so access is checked the same way for every product
    router.push(`/login?next=${encodeURIComponent(`/products?open=${p.id}`)}`);
  };
  const signOut = async () => {
    try { await fetch(`${API}/api/logout`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: "{}" }); } catch { /* already */ }
    setS({ state: "out" });
  };
  const me = s.state === "in" ? s.me : null;
  const suite = PRODUCTS.filter((p) => p.can);
  const yours = me ? suite.filter((p) => p.can!(me)).length : 0;
  const shown = PRODUCTS.filter((p) => group === "All" || p.group === group);

  return (
    <div className="min-h-full bg-white text-ink">
      {/* top bar */}
      <header className="sticky top-0 z-30 border-b border-white/10 bg-[#161616]/95 text-white backdrop-blur">
        <div className="mx-auto flex h-14 max-w-6xl items-center gap-3 px-6">
          <div className="flex size-7 items-center justify-center rounded-lg bg-brand"><ShieldCheck className="size-4" /></div>
          <span className="text-[15px] font-semibold tracking-tight">TTU Online <span className="font-normal text-neutral-400">AI Platform</span></span>
          <span className="ml-auto" />
          {s.state === "loading" ? <span className="h-8 w-28 animate-pulse rounded-lg bg-white/10" />
            : me ? (
              <div className="flex items-center gap-2">
                <span className="hidden text-right leading-tight sm:block">
                  <span className="block text-[13px] font-medium">{me.name}</span>
                  <span className="block text-[11px] text-neutral-400">{ROLE_LABEL[me.role] ?? "Member"}</span>
                </span>
                <span aria-hidden className="grid size-8 place-items-center rounded-full bg-brand text-[11px] font-semibold">{initials(me.name)}</span>
                <button onClick={signOut} title="Sign out" aria-label="Sign out" className="rounded-lg p-2 text-neutral-400 hover:bg-white/10 hover:text-white"><LogOut className="size-4" /></button>
              </div>
            ) : (
              <button onClick={() => router.push("/login?next=%2Fproducts")} className="flex h-8 items-center gap-1.5 rounded-lg bg-white px-3 text-[13px] font-medium text-ink hover:bg-neutral-200">
                <LogIn className="size-3.5" /> Sign in
              </button>
            )}
        </div>
      </header>

      {/* hero */}
      <section className="relative overflow-hidden bg-[#161616] text-white">
        <div aria-hidden className="pointer-events-none absolute -right-40 -top-40 size-[520px] rounded-full bg-brand/25 blur-3xl" />
        <div aria-hidden className="pointer-events-none absolute -bottom-48 -left-32 size-[420px] rounded-full bg-white/[0.04]" />
        <div className="relative mx-auto max-w-6xl px-6 pb-24 pt-16 sm:pt-20">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-white/15 bg-white/5 px-3 py-1 text-xs text-neutral-300">
            <KeyRound className="size-3" /> {PRODUCTS.length} products, built in-house
          </span>
          <h1 className="mt-5 max-w-3xl text-[34px] font-semibold leading-[1.1] tracking-tight sm:text-[48px]">
            Everything built for TTU Online, in one place.
          </h1>
          <p className="mt-4 max-w-2xl text-[16px] leading-relaxed text-white/60">
            The assistants students talk to, the tools that keep their answers right, and the apps the team runs its own work on.
          </p>
          <div className="mt-8 flex flex-wrap items-center gap-3">
            {me ? (
              <span className="inline-flex items-center gap-2 rounded-xl bg-white/10 px-4 py-2.5 text-sm">
                <Check className="size-4 text-emerald-400" /> Signed in as <b className="font-semibold">{me.name}</b>
                <span className="text-white/50">· {yours} of {suite.length} open with this sign-in</span>
              </span>
            ) : s.state === "out" ? (
              <>
                <button onClick={() => router.push("/login?next=%2Fproducts")} className="inline-flex h-11 items-center gap-2 rounded-xl bg-brand px-5 text-sm font-medium hover:bg-brand-dark">
                  Sign in <ArrowRight className="size-4" />
                </button>
                <a href="#products" className="inline-flex h-11 items-center rounded-xl border border-white/15 px-5 text-sm font-medium text-white/80 hover:bg-white/5">Browse products</a>
              </>
            ) : s.state === "offline" ? (
              <span className="rounded-xl bg-orange-500/15 px-4 py-2.5 text-sm text-orange-200">Can&apos;t reach the server. Check that you&apos;re on the TTU network or VPN.</span>
            ) : <span className="h-11 w-72 animate-pulse rounded-xl bg-white/10" />}
          </div>
        </div>
      </section>

      {/* products */}
      <main id="products" className="relative mx-auto -mt-12 max-w-6xl scroll-mt-20 px-6 pb-20">
        <h2 className="sr-only">Products</h2>
        <div className="mb-5 flex flex-wrap items-center gap-1.5 rounded-2xl border border-line bg-white p-1.5 shadow-[0_1px_2px_rgba(0,0,0,0.04)]" role="tablist" aria-label="Kinds of product">
          {(["All", ...GROUPS] as const).map((g) => {
            const n = g === "All" ? PRODUCTS.length : PRODUCTS.filter((p) => p.group === g).length;
            return (
              <button key={g} role="tab" aria-selected={group === g} onClick={() => setGroup(g)}
                className={cn("flex items-center gap-1.5 rounded-xl px-3 py-1.5 text-[13px] font-medium transition-colors", group === g ? "bg-ink text-white" : "text-neutral-600 hover:bg-neutral-100 hover:text-ink")}>
                {g}<span className={cn("text-[11px] tabular-nums", group === g ? "text-white/60" : "text-neutral-400")}>{n}</span>
              </button>
            );
          })}
        </div>
        <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
          {shown.map((p) => (
            <div key={p.id} className="relative">
              <ProductCard p={p} session={s} onOpen={() => open(p)} />
              {p.more && <Link href={p.more} className="absolute bottom-5 right-5 z-10 text-[12.5px] font-medium text-muted underline-offset-2 hover:text-ink hover:underline">Learn more</Link>}
            </div>
          ))}
        </div>

        {/* how access works */}
        <section className="mt-20 rounded-3xl border border-line bg-subtle p-8 sm:p-10">
          <h2 className="text-lg font-semibold tracking-tight">How access works</h2>
          <div className="mt-6 grid gap-6 sm:grid-cols-3">
            {[
              { n: "1", t: "Sign in once", d: "Use the name or email and password your administrator gave you. This browser remembers it for 30 days." },
              { n: "2", t: "Open what's yours", d: "Products that use this sign-in open straight away when you have access; the rest are marked with a lock. Apps marked “Own sign-in” open in a new tab and ask for their own account." },
              { n: "3", t: "Need more?", d: <>Ask for access at <a className="font-medium text-ink underline underline-offset-2" href={`mailto:${CONTACT}?subject=${encodeURIComponent("Access request")}`}>{CONTACT}</a>.</> },
            ].map((x) => (
              <div key={x.n} className="flex gap-3">
                <span className="grid size-7 shrink-0 place-items-center rounded-full bg-ink text-xs font-semibold text-white">{x.n}</span>
                <div><p className="text-sm font-semibold">{x.t}</p><p className="mt-1 text-[13px] leading-relaxed text-muted">{x.d}</p></div>
              </div>
            ))}
          </div>
        </section>
      </main>

      <footer className="border-t border-line">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-6 py-6 text-xs text-muted">
          <span>Texas Tech University · TTU Online · Internal tools for authorized staff</span>
          <a href={`mailto:${CONTACT}`} className="flex items-center gap-1.5 hover:text-ink"><Mail className="size-3.5" /> {CONTACT}</a>
        </div>
      </footer>

      {denied && me && <NoAccess p={denied} me={me} onClose={() => setDenied(null)} onSignOut={() => { setDenied(null); signOut(); }} />}
    </div>
  );
}

function ProductCard({ p, session, onOpen }: { p: Product; session: Session; onOpen: () => void }) {
  const me = session.state === "in" ? session.me : null;
  const own = !!p.url, none = !p.url && !p.href;        // an app of its own; a service with no screen
  const allowed = own || none ? null : me ? p.can!(me) : null;            // null: not known, or not ours to check
  return (
    <button onClick={onOpen} disabled={none || (!own && session.state === "loading")}
      className={cn("group relative flex h-full w-full flex-col overflow-hidden rounded-2xl border border-line bg-white text-left shadow-[0_1px_2px_rgba(0,0,0,0.04)] transition-all",
        !none && "hover:-translate-y-0.5 hover:border-neutral-300 hover:shadow-[0_16px_40px_-18px_rgba(0,0,0,0.25)]", "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand",
        none && "cursor-default")}>
      {/* the product itself: a screenshot, or its icon on its colour */}
      <div className={cn("relative aspect-[16/9] w-full overflow-hidden border-b border-line", p.shot ? "bg-neutral-100" : p.tint)}>
        {p.shot
          // eslint-disable-next-line @next/next/no-img-element
          ? <img src={`${SHOTS}/${p.shot}`} alt={`${p.name} screen`} loading="lazy" className={cn("size-full object-cover object-top transition-transform duration-500 group-hover:scale-[1.03]", allowed === false && "opacity-60 grayscale")} />
          : <span className="absolute inset-0 grid place-items-center bg-gradient-to-br from-white/15 to-black/20 text-white"><p.icon className="size-12 opacity-90" strokeWidth={1.5} /></span>}
        <span className="absolute right-3 top-3">
          {allowed === true && <span className="inline-flex items-center gap-1 rounded-full bg-emerald-600 px-2 py-0.5 text-[11px] font-medium text-white shadow-sm"><Check className="size-3" /> Access</span>}
          {allowed === false && <span className="inline-flex items-center gap-1 rounded-full bg-neutral-800/85 px-2 py-0.5 text-[11px] font-medium text-white shadow-sm"><Lock className="size-3" /> No access</span>}
          {own && <span className="inline-flex items-center gap-1 rounded-full bg-white/90 px-2 py-0.5 text-[11px] font-medium text-neutral-700 shadow-sm backdrop-blur"><KeyRound className="size-3" /> Own sign-in</span>}
        </span>
      </div>
      <div className="flex flex-1 flex-col p-5">
        <div className="flex items-center gap-2.5">
          <span className={cn("grid size-8 shrink-0 place-items-center rounded-lg text-white", p.tint)}><p.icon className="size-4" /></span>
          <h3 className="min-w-0 flex-1 truncate text-[16px] font-semibold tracking-tight">{p.name}</h3>
          <span className="shrink-0 text-[10.5px] font-medium uppercase tracking-wider text-neutral-400">{p.group}</span>
        </div>
        <p className="mt-2.5 text-[13.5px] leading-relaxed text-neutral-700">{p.tagline}</p>
        <ul className="mt-3 space-y-1.5">
          {p.points.map((x) => (
            <li key={x} className="flex gap-2 text-[12.5px] text-muted"><Check className="mt-0.5 size-3.5 shrink-0 text-neutral-300" />{x}</li>
          ))}
        </ul>
        <span className={cn("mt-auto flex items-center gap-1.5 pt-5 text-[13px] font-medium", allowed === false || none ? "text-muted" : "text-ink")}>
          {none ? p.service
            : own ? <>Open {p.name} <ArrowUpRight className="size-3.5 transition-transform group-hover:-translate-y-0.5 group-hover:translate-x-0.5" /></>
            : allowed === true ? <>Open {p.name} {p.external ? <ArrowUpRight className="size-3.5" /> : <ArrowRight className="size-3.5 transition-transform group-hover:translate-x-0.5" />}</>
            : allowed === false ? <>Request access <ArrowRight className="size-3.5" /></>
            : session.state === "loading" ? <span className="h-4 w-24 animate-pulse rounded bg-neutral-100" />
            : <>Sign in to open <ArrowRight className="size-3.5 transition-transform group-hover:translate-x-0.5" /></>}
        </span>
      </div>
    </button>
  );
}

function NoAccess({ p, me, onClose, onSignOut }: { p: Product; me: Me; onClose: () => void; onSignOut: () => void }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);
  const subject = encodeURIComponent(`Access request: ${p.name}`);
  const body = encodeURIComponent(`Hi,\n\nPlease give my account (${me.email ?? me.name}) access to ${p.name}.\n\nThanks`);
  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/40 p-4 backdrop-blur-[2px]" onMouseDown={onClose}>
      <div role="dialog" aria-modal="true" aria-labelledby="noaccess-title" onMouseDown={(e) => e.stopPropagation()}
        className="rise w-full max-w-md rounded-2xl bg-white p-6 shadow-2xl">
        <div className="flex items-start justify-between">
          <span className="grid size-11 place-items-center rounded-xl bg-neutral-100"><Lock className="size-5 text-neutral-600" /></span>
          <button onClick={onClose} aria-label="Close" className="rounded-lg p-1.5 text-neutral-400 hover:bg-neutral-100 hover:text-ink"><X className="size-4" /></button>
        </div>
        <h2 id="noaccess-title" className="mt-4 text-lg font-semibold tracking-tight">You don&apos;t have access to {p.name}</h2>
        <p className="mt-2 text-sm leading-relaxed text-neutral-700">
          Your account doesn&apos;t have permission to access this. Contact <a className="font-medium text-brand underline underline-offset-2" href={`mailto:${CONTACT}?subject=${subject}&body=${body}`}>{CONTACT}</a> for access.
        </p>
        <div className="mt-6 flex flex-wrap items-center gap-2">
          <a href={`mailto:${CONTACT}?subject=${subject}&body=${body}`} className="inline-flex h-9 items-center gap-1.5 rounded-[10px] bg-brand px-3.5 text-[13px] font-medium text-white hover:bg-brand-dark">
            <Mail className="size-3.5" /> Email for access
          </a>
          <button onClick={onClose} className="inline-flex h-9 items-center rounded-[10px] border border-line px-3.5 text-[13px] font-medium hover:bg-subtle">Close</button>
        </div>
        <p className="mt-5 border-t border-line pt-3 text-xs text-muted">
          Signed in as <b className="font-medium text-ink">{me.name}</b>. Not you? <button onClick={onSignOut} className="font-medium text-ink underline underline-offset-2">Sign out</button>
        </p>
      </div>
    </div>
  );
}

