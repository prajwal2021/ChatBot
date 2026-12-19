"use client";
import { Activity, BarChart3, BookOpenCheck, ChevronDown, FlaskConical, KeyRound, Lock, LogOut, Orbit, Settings, ShieldCheck } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { api, useApi } from "@/lib/api";
import { initials, ROLE_HINT, ROLE_LABEL, useMe, type Me } from "@/lib/me";
import { cn } from "@/lib/utils";
import { Badge, Button, Card, inputCls, Label, useToast } from "./ui";

export async function signOut(router: ReturnType<typeof useRouter>) {
  try { await api("/api/logout", { body: {} }); } catch { /* signed out already: still go to the login page */ }
  router.replace("/login");
}

/** The round initials badge for the signed-in person. */
export function ProfileIcon({ name, className }: { name: string; className?: string }) {
  return <span aria-hidden className={cn("grid size-7 shrink-0 place-items-center rounded-full bg-brand text-[11px] font-semibold text-white", className)}>{initials(name)}</span>;
}

/** The profile icon in a dark top bar, with Settings, Change password and Sign out under it.
 *  `settings` is where Settings lives from here (inside a knowledge base it keeps the side menu). */
export function ProfileMenu({ settings = "/settings", up = false, wide = false }: { settings?: string; up?: boolean; wide?: boolean }) {
  const router = useRouter();
  const { data: me } = useMe();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const h = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    window.addEventListener("mousedown", h);
    window.addEventListener("keydown", k);
    return () => { window.removeEventListener("mousedown", h); window.removeEventListener("keydown", k); };
  }, []);
  if (!me) return <span className="size-7" />;
  const item = "flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[13px] hover:bg-neutral-100";
  return (
    <div ref={ref} className={cn("relative", wide && "w-full")}>
      <button onClick={() => setOpen((o) => !o)} aria-expanded={open} aria-haspopup="menu" aria-label="Your account"
        className={cn("flex items-center gap-2 rounded-lg text-left text-[13px] text-white hover:bg-white/10", wide ? "h-10 w-full px-2" : "h-9 px-1.5")}>
        <ProfileIcon name={me.name} />
        {wide && (
          <span className="min-w-0 flex-1">
            <span className="block truncate font-medium leading-tight">{me.name}</span>
            <span className="block truncate text-[11px] leading-tight text-neutral-400">{ROLE_LABEL[me.role] ?? "Member"}</span>
          </span>
        )}
        <ChevronDown className="size-3.5 text-neutral-400" />
      </button>
      {open && (
        <div role="menu" className={cn("rise absolute z-40 w-64 rounded-xl border border-line bg-white p-1 text-ink shadow-lg",
          up ? "bottom-full mb-1" : "top-full mt-1", wide ? "left-0 right-0 w-auto" : "right-0")}>
          <div className="flex items-center gap-2.5 px-2 pb-2 pt-1.5">
            <ProfileIcon name={me.name} className="size-9 text-xs" />
            <div className="min-w-0">
              <p className="truncate text-[13px] font-semibold">{me.name}</p>
              {me.email && <p className="truncate text-xs text-muted">{me.email}</p>}
              <p className="text-xs text-muted">{ROLE_LABEL[me.role] ?? "Member"}</p>
            </div>
          </div>
          <div className="my-1 border-t border-line" />
          <Link role="menuitem" href={settings} onClick={() => setOpen(false)} className={item}><Settings className="size-3.5" /> Settings</Link>
          <Link role="menuitem" href={`${settings}#password`} onClick={() => setOpen(false)} className={item}><KeyRound className="size-3.5" /> Change password</Link>
          {me.logs && <Link role="menuitem" href="/logs" onClick={() => setOpen(false)} className={item}><Activity className="size-3.5" /> Logs</Link>}
          <div className="my-1 border-t border-line" />
          <button role="menuitem" onClick={() => signOut(router)} className={item}><LogOut className="size-3.5" /> Sign out</button>
        </div>
      )}
    </div>
  );
}

/** Settings: who you are, what you can open, and your password. Shown on /settings and inside a knowledge base. */
export function AccountSettings() {
  const { data: me, reload } = useMe();
  const must = !!me?.must_change_password;
  return (
    <div className="grid max-w-4xl gap-5 lg:grid-cols-2">
      {must && (
        <div role="alert" className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-[13px] text-amber-900 lg:col-span-2">
          <b>Choose your own password to continue.</b> The one you signed in with was set by an admin.
        </div>
      )}
      {me && <Profile me={me} />}
      <PasswordCard must={must} onDone={reload} />
      {me?.personal_kb && !must && <UsageCard admin={me.is_admin} />}
    </div>
  );
}

type Usage = { month: string; questions: number; chats: number; studio: number; added: number; projects: number; sources: number; bytes: number;
  days?: { day: string; questions: number }[] };
const mb = (n: number) => (n < 1048576 ? `${Math.max(1, Math.round(n / 1024))} KB` : `${(n / 1048576).toFixed(1)} MB`);

/** Personal KB use this month: the numbers, a bar per day, what you keep; and, for admins, everyone's month. */
function UsageCard({ admin }: { admin: boolean }) {
  const mine = useApi<Usage>("/api/personal/usage");
  const all = useApi<{ month: string; people: (Usage & { id: number; name: string })[]; total: Usage }>(admin ? "/api/personal/usage/everyone" : null);
  const u = mine.data;
  if (!u) return null;
  const [y, m] = u.month.split("-").map(Number);
  const daysIn = new Date(y, m, 0).getDate();
  const per = new Map((u.days ?? []).map((d) => [Number(d.day.slice(8, 10)), d.questions]));
  const top = Math.max(1, ...per.values());
  const label = new Date(y, m - 1, 1).toLocaleDateString(undefined, { month: "long", year: "numeric" });
  return (
    <Card className="p-5 lg:col-span-2">
      <div className="mb-4 flex items-baseline justify-between">
        <h2 className="flex items-center gap-1.5 text-sm font-semibold"><BarChart3 className="size-4" /> Your Personal KB use</h2>
        <span className="text-xs text-muted">{label}</span>
      </div>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {[["Questions asked", u.questions], ["New chats", u.chats], ["Studio documents", u.studio], ["Sources added", u.added]].map(([k, v]) => (
          <div key={k as string} className="rounded-xl bg-subtle px-3.5 py-3"><p className="text-[22px] font-semibold tabular-nums">{(v as number).toLocaleString()}</p><p className="text-xs text-muted">{k}</p></div>
        ))}
      </div>
      <div className="mt-4 flex h-16 items-end gap-[3px]" role="img" aria-label={`Questions per day in ${label}`}>
        {Array.from({ length: daysIn }, (_, i) => {
          const n = per.get(i + 1) ?? 0;
          return <div key={i} title={`${label.split(" ")[0]} ${i + 1}: ${n} ${n === 1 ? "question" : "questions"}`} className={cn("flex-1 rounded-t", n ? "bg-ink" : "bg-neutral-200")} style={{ height: `${n ? Math.max(8, (n / top) * 100) : 4}%` }} />;
        })}
      </div>
      <p className="mt-2 text-xs text-muted">{u.projects} {u.projects === 1 ? "project" : "projects"} you own · {u.sources.toLocaleString()} sources · {mb(u.bytes)} stored</p>
      {admin && all.data && (
        <div className="mt-6">
          <h3 className="mb-2 text-[13px] font-semibold">Everyone this month <span className="font-normal text-muted">· admins only</span></h3>
          <div className="overflow-hidden rounded-xl border border-line">
            <table className="w-full text-left text-[13px]">
              <thead className="bg-subtle text-xs text-muted"><tr><th className="px-3 py-2 font-medium">Person</th>{["Questions", "Chats", "Studio", "Added", "Stored"].map((h) => <th key={h} className="px-3 py-2 text-right font-medium">{h}</th>)}</tr></thead>
              <tbody className="divide-y divide-line">
                {all.data.people.filter((r) => r.questions || r.chats || r.added || r.sources).map((r) => (
                  <tr key={r.id}><td className="px-3 py-2">{r.name}</td>{[r.questions, r.chats, r.studio, r.added].map((v, i) => <td key={i} className="px-3 py-2 text-right tabular-nums">{v.toLocaleString()}</td>)}<td className="px-3 py-2 text-right tabular-nums text-muted">{mb(r.bytes)}</td></tr>
                ))}
                <tr className="bg-subtle font-medium"><td className="px-3 py-2">Total</td>{[all.data.total.questions, all.data.total.chats, all.data.total.studio, all.data.total.added].map((v, i) => <td key={i} className="px-3 py-2 text-right tabular-nums">{v.toLocaleString()}</td>)}<td className="px-3 py-2 text-right tabular-nums">{mb(all.data.total.bytes)}</td></tr>
              </tbody>
            </table>
          </div>
        </div>
      )}
    </Card>
  );
}

function Profile({ me }: { me: Me }) {
  const row = "flex items-baseline justify-between gap-4 border-b border-line py-2.5 text-[13px] last:border-b-0";
  return (
    <Card className="p-5">
      <div className="mb-4 flex items-center gap-3">
        <ProfileIcon name={me.name} className="size-11 text-sm" />
        <div className="min-w-0">
          <h2 className="truncate text-base font-semibold">{me.name}</h2>
          <p className="truncate text-[13px] text-muted">{me.email ?? "No email on file"}</p>
        </div>
      </div>
      <div className={row}><span className="text-muted">Role</span><Badge tone={me.role === "admin" ? "violet" : me.role === "kb_owner" ? "blue" : "neutral"}>{ROLE_LABEL[me.role] ?? "Member"}</Badge></div>
      <p className="-mt-1 pb-2.5 text-xs text-muted">{ROLE_HINT[me.role]}</p>
      <div className={row}>
        <span className="flex items-center gap-1.5 text-muted"><BookOpenCheck className="size-3.5" /> Knowledge bases</span>
        <span className="text-right">
          {me.kbs.length === 0 ? <span className="text-muted">None</span> : me.kbs.map((k) => (
            <span key={k.key} className="block">
              {k.name}
              <span className="text-xs text-muted">{me.is_admin || me.owns.includes(k.key) ? " · owner" : me.kb_view_only ? " · view only" : k.whole ? " · reviewer" : " · some categories"}</span>
            </span>
          ))}
        </span>
      </div>
      <div className={row}><span className="flex items-center gap-1.5 text-muted"><Lock className="size-3.5" /> Personal KB</span><span>{me.personal_kb ? (me.pk_can_create ? "On · creates projects" : "On") : "Off"}</span></div>
      <div className={row}><span className="flex items-center gap-1.5 text-muted"><Orbit className="size-3.5" /> Orbit &amp; Worklog</span><span>{me.orbit ? "On" : "Off"}</span></div>
      <div className={row}><span className="flex items-center gap-1.5 text-muted"><FlaskConical className="size-3.5" /> AgentScope</span><span>{me.agentscope ? "On" : "Off"}</span></div>
      <p className="mt-3 flex items-start gap-1.5 text-xs text-muted"><ShieldCheck className="mt-px size-3.5 shrink-0" /> To change your name, email or access, ask an admin.</p>
    </Card>
  );
}

function PasswordCard({ must, onDone }: { must: boolean; onDone: () => void }) {
  const toast = useToast();
  const router = useRouter();
  const params = useSearchParams();
  const [pw, setPw] = useState({ current: "", next: "", again: "" });
  const [busy, setBusy] = useState(false);
  const set = (k: keyof typeof pw) => (e: React.ChangeEvent<HTMLInputElement>) => setPw({ ...pw, [k]: e.target.value });
  const mismatch = pw.again.length > 0 && pw.again !== pw.next;
  const same = pw.next.length > 0 && pw.next === pw.current;
  const ready = pw.current && pw.next.length >= 8 && pw.next === pw.again && !same;
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      await api("/api/me/password", { body: { current: pw.current, new: pw.next } });
      setPw({ current: "", next: "", again: "" });
      toast("Password changed. Other devices were signed out.");
      onDone();
      if (must) router.replace(params.get("next") || "/");   // they were sent here first: on to where they were going
    } catch (err) { toast((err as Error).message, true); } finally { setBusy(false); }
  };
  return (
    <Card className={cn("scroll-mt-6 p-5", must && "ring-2 ring-amber-300")}>
      <h2 id="password" className="mb-1 flex items-center gap-1.5 text-sm font-semibold"><KeyRound className="size-4" /> {must ? "Choose your password" : "Change password"}</h2>
      <p className="mb-4 text-[13px] text-muted">At least 8 characters. Changing it signs you out on your other devices.</p>
      <form onSubmit={save}>
        <Label>{must ? "Password you signed in with" : "Current password"}</Label>
        <input type="password" autoComplete="current-password" autoFocus={must} className={inputCls} value={pw.current} onChange={set("current")} />
        <div className="h-3" />
        <Label>New password</Label>
        <input type="password" autoComplete="new-password" className={inputCls} value={pw.next} onChange={set("next")} />
        <div className="h-3" />
        <Label>New password again</Label>
        <input type="password" autoComplete="new-password" className={inputCls} value={pw.again} onChange={set("again")} />
        {mismatch && <p className="mt-2 text-sm text-red-600">The new passwords don&rsquo;t match.</p>}
        {same && <p className="mt-2 text-sm text-red-600">Choose a password different from the current one.</p>}
        <Button type="submit" variant="primary" busy={busy} disabled={!ready} className="mt-4">{must ? "Save and continue" : "Change password"}</Button>
      </form>
      <p className="mt-4 border-t border-line pt-3 text-xs text-muted">Forgot it? Sign out and choose &ldquo;Forgot your password?&rdquo; on the sign-in page: an admin is told and sets a new one for you.</p>
    </Card>
  );
}
