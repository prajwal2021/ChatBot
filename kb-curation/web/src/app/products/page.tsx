"use client";
import { ArrowRight, ArrowUpRight, BookOpenCheck, Check, FlaskConical, KeyRound, Lock, LogIn, LogOut, Mail, Orbit, Radar, ShieldCheck, Users, Waypoints, X, type LucideIcon } from "lucide-react";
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

type Product = {
  id: string; name: string; tagline: string; points: string[]; icon: LucideIcon; tint: string;
  group: "Curate" | "Evaluate" | "Your work";
  href: (me: Me) => string;          // where it opens, inside this app ("/…") or elsewhere on the site ("//…" for AgentScope)
  external?: boolean;                 // another app on this site: full page load, and sign-in returns there with ?back=
  can: (me: Me) => boolean;           // what /api/me says this person may open
  more?: string;                      // a page about the product, for anyone
};

const firstWhole = (me: Me) => me.kbs.find((k) => k.whole)?.key;

const PRODUCTS: Product[] = [
  { id: "kb", name: "KB Curation", group: "Curate", icon: BookOpenCheck, tint: "bg-brand",
    tagline: "Keep every chatbot's knowledge base accurate and current.",
    points: ["Watches the TTU pages each article comes from", "AI drafts the edits; a reviewer approves", "Releases and publishes to the live chatbots"],
    href: () => "/", can: (me) => me.is_admin || me.kbs.length > 0 },
  { id: "signal", name: "Signal", group: "Curate", icon: Radar, tint: "bg-amber-500",
    tagline: "What students asked that the assistants couldn't answer.",
    points: ["Missed questions grouped by topic", "Links each gap to the article that should cover it", "Shows when a fix really worked"],
    href: (me) => `/${firstWhole(me) ?? me.kbs[0]?.key}/signal`, can: (me) => me.is_admin || !!firstWhole(me) },
  { id: "agentscope", name: "AgentScope", group: "Evaluate", icon: FlaskConical, tint: "bg-violet-600", external: true,
    tagline: "Judges every chatbot and phone-agent answer.",
    points: ["Flags hallucinations and policy misses", "Scores chat and voice side by side", "Feeds Signal with every gap"],
    href: () => "/agentscope/", can: (me) => me.is_admin || me.agentscope },
  { id: "personal", name: "Personal KB", group: "Your work", icon: Lock, tint: "bg-ink",
    tagline: "Your own files and notes, with an assistant that answers from them.",
    points: ["New chat opens at once, across every project", "Upload PDFs, Word files and notes; private or shared", "Answers cite the exact passage"],
    href: () => "/personal", can: (me) => me.personal_kb, more: "/products/personal-kb" },
  { id: "atlas", name: "Atlas", group: "Your work", icon: Waypoints, tint: "bg-indigo-600",
    tagline: "Everything you did in Claude, as one map and one memory.",
    points: ["Keeps every Claude conversation whole", "Decisions, tasks and open questions, each with its quote", "Claude and your chat pick up where you left off"],
    href: () => "/personal/atlas", can: (me) => me.personal_kb },
  { id: "team", name: "Team KB", group: "Your work", icon: Users, tint: "bg-sky-600",
    tagline: "Ask about what everyone on the dev team is working on.",
    points: ["Searches the team's Personal KB projects", "Ask about one person, a role or everyone", "Private to whoever asks"],
    href: () => "/personal/team", can: (me) => !!me.team_role },
  { id: "orbit", name: "Orbit & Worklog", group: "Your work", icon: Orbit, tint: "bg-emerald-600",
    tagline: "Projects, sprints and issues, with a live map of who is on what.",
    points: ["Boards, backlog and sprints like Jira", "Fills itself from your Claude sessions", "Timesheets and reports"],
    href: () => "/work", can: (me) => me.orbit },
];

type Session = { state: "loading" } | { state: "out" } | { state: "in"; me: Me } | { state: "offline" };

export default function ProductsPage() {
  const router = useRouter();
  const [s, setS] = useState<Session>({ state: "loading" });
  const [denied, setDenied] = useState<Product | null>(null);

  const go = (p: Product, me: Me) => {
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
        const want = PRODUCTS.find((p) => p.id === new URLSearchParams(window.location.search).get("open"));
        if (want) {
          window.history.replaceState(null, "", window.location.pathname);
          go(want, me);
        }
      })
      .catch(() => setS({ state: "offline" }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const open = (p: Product) => {
    if (s.state === "in") return go(p, s.me);
    // not signed in: sign in first, then back here to open it, so access is checked the same way for every product
    router.push(`/login?next=${encodeURIComponent(`/products?open=${p.id}`)}`);
  };
  const signOut = async () => {
    try { await fetch(`${API}/api/logout`, { method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body: "{}" }); } catch { /* already */ }
    setS({ state: "out" });
  };
  const me = s.state === "in" ? s.me : null;
  const yours = me ? PRODUCTS.filter((p) => p.can(me)).length : 0;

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
            <KeyRound className="size-3" /> One sign-in for every tool
          </span>
          <h1 className="mt-5 max-w-3xl text-[34px] font-semibold leading-[1.1] tracking-tight sm:text-[48px]">
            The tools that keep TTU&apos;s assistants accurate, in one place.
          </h1>
          <p className="mt-4 max-w-2xl text-[16px] leading-relaxed text-white/60">
            Curate the knowledge the chatbots answer from, see what they got wrong, and run your own work, all with the account your administrator set up.
          </p>
          <div className="mt-8 flex flex-wrap items-center gap-3">
            {me ? (
              <span className="inline-flex items-center gap-2 rounded-xl bg-white/10 px-4 py-2.5 text-sm">
                <Check className="size-4 text-emerald-400" /> Signed in as <b className="font-semibold">{me.name}</b>
                <span className="text-white/50">· {yours} of {PRODUCTS.length} products open to you</span>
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
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {PRODUCTS.map((p) => (
            <div key={p.id} className="relative">
              <ProductCard p={p} session={s} onOpen={() => open(p)} />
              {p.more && <Link href={p.more} className="absolute bottom-6 right-6 z-10 text-[12.5px] font-medium text-muted underline-offset-2 hover:text-ink hover:underline">Learn more</Link>}
            </div>
          ))}
        </div>

        {/* how access works */}
        <section className="mt-20 rounded-3xl border border-line bg-subtle p-8 sm:p-10">
          <h2 className="text-lg font-semibold tracking-tight">How access works</h2>
          <div className="mt-6 grid gap-6 sm:grid-cols-3">
            {[
              { n: "1", t: "Sign in once", d: "Use the name or email and password your administrator gave you. This browser remembers it for 30 days." },
              { n: "2", t: "Open what's yours", d: "Every product you have access to opens straight away. The rest are marked with a lock." },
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
  const allowed = me ? p.can(me) : null;            // null: not known (not signed in)
  return (
    <button onClick={onOpen} disabled={session.state === "loading"}
      className={cn("group relative flex h-full flex-col rounded-2xl border border-line bg-white p-6 text-left shadow-[0_1px_2px_rgba(0,0,0,0.04)] transition-all",
        "hover:-translate-y-0.5 hover:border-neutral-300 hover:shadow-[0_10px_30px_-12px_rgba(0,0,0,0.18)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand",
        allowed === false && "bg-white/70")}>
      <div className="flex items-start justify-between gap-3">
        <span className={cn("grid size-11 place-items-center rounded-xl text-white", p.tint, allowed === false && "opacity-40 grayscale")}><p.icon className="size-5" /></span>
        {allowed === true && <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700"><Check className="size-3" /> Access</span>}
        {allowed === false && <span className="inline-flex items-center gap-1 rounded-full bg-neutral-100 px-2 py-0.5 text-[11px] font-medium text-neutral-600"><Lock className="size-3" /> No access</span>}
        {p.external && allowed !== false && <ArrowUpRight className="size-4 text-neutral-300 group-hover:text-ink" />}
      </div>
      <p className="mt-4 text-[11px] font-medium uppercase tracking-wider text-neutral-400">{p.group}</p>
      <h3 className="mt-0.5 text-base font-semibold tracking-tight">{p.name}</h3>
      <p className="mt-1 text-[13px] leading-relaxed text-muted">{p.tagline}</p>
      <ul className="mt-4 space-y-1.5">
        {p.points.map((x) => (
          <li key={x} className="flex gap-2 text-[13px] text-neutral-700"><Check className="mt-0.5 size-3.5 shrink-0 text-neutral-400" />{x}</li>
        ))}
      </ul>
      <span className={cn("mt-auto flex items-center gap-1.5 pt-6 text-[13px] font-medium", allowed === false ? "text-muted" : "text-ink")}>
        {allowed === true ? <>Open {p.name} <ArrowRight className="size-3.5 transition-transform group-hover:translate-x-0.5" /></>
          : allowed === false ? <>Request access <ArrowRight className="size-3.5" /></>
          : session.state === "loading" ? <span className="h-4 w-24 animate-pulse rounded bg-neutral-100" />
          : <>Sign in to open <ArrowRight className="size-3.5 transition-transform group-hover:translate-x-0.5" /></>}
      </span>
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

