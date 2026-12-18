"use client";
import { AlertCircle, ArrowRight, BookOpenCheck, Eye, EyeOff, GitCompareArrows, Link2, ShieldCheck } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent, type KeyboardEvent } from "react";
import { API, isNetworkError } from "@/lib/api";
import { Button, inputCls, Label } from "@/components/ui";
import { cn } from "@/lib/utils";

const POINTS = [
  { icon: Link2, title: "Watched at the source", text: "Each ServiceNow category is linked to the TTU pages its articles come from." },
  { icon: GitCompareArrows, title: "Changes proposed for you", text: "When a page changes, the AI drafts the exact edits for the affected articles." },
  { icon: ShieldCheck, title: "Nothing goes live unreviewed", text: "A reviewer approves every change before it reaches the chatbot." },
];

/** The page the sign-in was asked from, only if it is inside this app (a crafted link can't send people elsewhere). */
function next(): string {
  const n = new URLSearchParams(window.location.search).get("next") ?? "";
  return /^\/[^/\\]/.test(n) && !n.startsWith("/login") ? n : "/";
}

/** Another app on this server that signs in through KB Curation (AgentScope) and the page to return to there.
 * Only listed apps on this same site: a crafted link can't send people elsewhere. */
const SIGN_IN_APPS = /^\/agentscope(\/|\?|$)/;

function back(): string | null {
  const b = new URLSearchParams(window.location.search).get("back") ?? "";
  return SIGN_IN_APPS.test(b) && !b.includes("//") ? b : null;
}

/** To the page sign-in was asked from: in this app, or back to AgentScope (a full page load, outside this app). */
function go(router: ReturnType<typeof useRouter>) {
  const b = back();
  if (b) window.location.href = b;
  else router.replace(next());
}

export default function LoginPage() {
  const router = useRouter();
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [show, setShow] = useState(false);
  const [caps, setCaps] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // already signed in (e.g. the login page was bookmarked): go straight in
  useEffect(() => {
    fetch(`${API}/api/me`, { credentials: "include", cache: "no-store" })
      .then((r) => { if (r.ok) go(router); })
      .catch(() => {});
  }, [router]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      // called directly (not through api()) so a wrong password shows here instead of reloading the page
      const r = await fetch(`${API}/api/login`, {
        method: "POST", credentials: "include", cache: "no-store",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: name.trim(), password }),
      });
      if (!r.ok) {
        const j = await r.json().catch(() => ({}));
        throw new Error(r.status === 401 ? "That name or email and password don't match. Check both and try again." : j.detail || `Sign-in failed (${r.status})`);
      }
      const j = await r.json().catch(() => ({}));
      if (j.must_change_password) router.replace(`/settings?next=${encodeURIComponent(next())}`);   // their own password first
      else go(router);
    } catch (e) {
      const m = (e as Error).message;
      setErr(isNetworkError(e) ? "Can't reach the KB Curation server. Check that you are on the TTU network or VPN." : m);
      setBusy(false);
    }
  };
  const capsCheck = (e: KeyboardEvent<HTMLInputElement>) => setCaps(e.getModifierState?.("CapsLock") ?? false);

  return (
    <div className="flex min-h-full flex-col bg-white lg:flex-row">
      <aside className="relative flex flex-col justify-between overflow-hidden bg-ink px-8 py-10 text-white lg:w-[46%] lg:px-14 lg:py-14">
        <div aria-hidden className="pointer-events-none absolute -right-32 -top-32 size-[420px] rounded-full bg-white/[0.04]" />
        <div aria-hidden className="pointer-events-none absolute -bottom-40 -left-24 size-[360px] rounded-full bg-white/[0.03]" />
        <div className="relative flex items-center gap-2.5">
          <div className="flex size-9 items-center justify-center rounded-xl bg-brand text-white"><BookOpenCheck className="size-5" /></div>
          <span className="text-lg font-semibold tracking-tight">KB Curation</span>
        </div>
        <div className="relative my-10 max-w-md lg:my-0">
          <h1 className="text-[28px] font-semibold leading-tight tracking-tight lg:text-[34px]">Keep the chatbot&apos;s knowledge accurate and up to date.</h1>
          <p className="mt-3 text-[15px] text-white/60">For the TTU Online and TTU K-12 chatbots.</p>
          <ul className="mt-8 hidden space-y-5 sm:block">
            {POINTS.map((p) => (
              <li key={p.title} className="flex gap-3.5">
                <span className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-white/10"><p.icon className="size-4" /></span>
                <span>
                  <span className="block text-[14px] font-medium">{p.title}</span>
                  <span className="block text-[13px] leading-relaxed text-white/55">{p.text}</span>
                </span>
              </li>
            ))}
          </ul>
        </div>
        <p className="relative hidden text-xs text-white/40 lg:block">Texas Tech University · Internal tool for authorized reviewers</p>
      </aside>

      <main className="flex flex-1 items-center justify-center px-6 py-12 lg:px-16">
        <div className="w-full max-w-[380px]">
          <h2 className="text-[22px] font-semibold tracking-tight">Sign in</h2>
          <p className="mt-1 text-sm text-muted">Use the name or email and the password your administrator set up for you.</p>

          <form onSubmit={submit} className="mt-7 space-y-4" noValidate>
            <div>
              <Label>Name or email</Label>
              <input id="name" autoFocus autoComplete="username" placeholder="e.g. Prajwal or you@ttu.edu" className={cn(inputCls, "h-10")}
                value={name} onChange={(e) => { setName(e.target.value); setErr(null); }} />
            </div>
            <div>
              <Label>Password</Label>
              <div className="relative">
                <input id="password" type={show ? "text" : "password"} autoComplete="current-password" className={cn(inputCls, "h-10 pr-10")}
                  value={password} onChange={(e) => { setPassword(e.target.value); setErr(null); }} onKeyUp={capsCheck} onKeyDown={capsCheck} />
                <button type="button" onClick={() => setShow((v) => !v)} aria-label={show ? "Hide password" : "Show password"}
                  className="absolute inset-y-0 right-0 flex w-10 items-center justify-center text-neutral-400 hover:text-ink">
                  {show ? <EyeOff className="size-4" /> : <Eye className="size-4" />}
                </button>
              </div>
              {caps && <p className="mt-1.5 text-xs text-amber-700">Caps Lock is on.</p>}
            </div>

            {err && (
              <div role="alert" className="flex gap-2 rounded-xl border border-orange-200 bg-orange-50 px-3 py-2.5 text-[13px] text-orange-700">
                <AlertCircle className="mt-0.5 size-4 shrink-0" /><span>{err}</span>
              </div>
            )}

            <Button type="submit" variant="primary" busy={busy} disabled={!name.trim() || !password} className="h-10 w-full">
              Sign in {!busy && <ArrowRight className="size-4" />}
            </Button>
          </form>

          <ForgotPassword name={name} />
        </div>
      </main>
    </div>
  );
}

/** "Forgot your password?": there is no email here, so the admins get a notice and set a new one. The answer is the
 *  same whether or not the account exists. */
function ForgotPassword({ name }: { name: string }) {
  const [open, setOpen] = useState(false);
  const [who, setWho] = useState("");
  const [state, setState] = useState<"idle" | "busy" | "sent" | "error">("idle");
  const [msg, setMsg] = useState("");
  const send = async (e: FormEvent) => {
    e.preventDefault();
    setState("busy");
    try {
      const r = await fetch(`${API}/api/password-help`, {
        method: "POST", credentials: "include", cache: "no-store",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: who.trim() }),
      });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `Request failed (${r.status})`);
      setState("sent");
    } catch (e) {
      setMsg(isNetworkError(e) ? "Can't reach the KB Curation server. Check that you are on the TTU network or VPN." : (e as Error).message);
      setState("error");
    }
  };
  return (
    <div className="mt-6 border-t border-line pt-4 text-xs leading-relaxed text-muted">
      {!open ? (
        <p>
          <button type="button" onClick={() => { setOpen(true); setWho(name.trim()); }} className="font-medium text-ink underline underline-offset-2">Forgot your password?</button>
          {" "}No account yet? Ask your KB Curation administrator.
        </p>
      ) : state === "sent" ? (
        <p role="status" className="rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-2.5 text-[13px] text-emerald-800">
          Request sent. If that account exists, an admin has been told and will set a new password for you. You&apos;ll choose your own the next time you sign in.
        </p>
      ) : (
        <form onSubmit={send} className="space-y-2">
          <p className="text-[13px] font-medium text-ink">Reset your password</p>
          <p>Enter your name or email. An admin is told and sets a temporary password, which you change when you next sign in.</p>
          <input aria-label="Name or email for the reset" autoFocus className={cn(inputCls, "h-9")} value={who} onChange={(e) => setWho(e.target.value)} placeholder="Name or email" />
          {state === "error" && <p className="text-orange-700">{msg}</p>}
          <div className="flex gap-2">
            <Button type="submit" size="sm" variant="primary" busy={state === "busy"} disabled={!who.trim()}>Ask for a reset</Button>
            <Button type="button" size="sm" onClick={() => { setOpen(false); setState("idle"); }}>Cancel</Button>
          </div>
        </form>
      )}
    </div>
  );
}
