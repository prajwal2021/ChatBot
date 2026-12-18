"use client";
/* Orbit's sign-in approval for Claude (OAuth): claude.ai or Claude Desktop sends people here to allow the Orbit
   connector. Signed out, api() takes them to the login page and back here. */
import { Check, Loader2, Orbit, ShieldCheck } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { api, useApi } from "@/lib/api";

export default function AuthorizePage() {
  return <Suspense fallback={null}><Authorize /></Suspense>;
}

function Authorize() {
  const q = useSearchParams();
  const client_id = q.get("client_id") ?? "", redirect_uri = q.get("redirect_uri") ?? "", code_challenge = q.get("code_challenge") ?? "", state = q.get("state") ?? "";
  const ok = !!(client_id && redirect_uri && code_challenge);
  const { data, error } = useApi<{ name: string; host: string; user: string; orbit: boolean; personal_kb: boolean }>(ok ? `/api/orbit/oauth/client?${new URLSearchParams({ client_id, redirect_uri })}` : null);
  const [busy, setBusy] = useState<"" | "allow" | "deny">("");
  const [err, setErr] = useState("");
  const answer = async (approve: boolean) => {
    setBusy(approve ? "allow" : "deny");
    setErr("");
    try {
      const r = await api<{ redirect: string }>("/api/orbit/oauth/approve", { body: { client_id, redirect_uri, code_challenge, state, approve } });
      window.location.href = r.redirect;
    } catch (e) {
      setErr((e as Error).message);
      setBusy("");
    }
  };
  return (
    <div className="grid min-h-full place-items-center bg-subtle px-4 py-12">
      <div className="w-full max-w-md rounded-2xl border border-line bg-white p-7 shadow-sm">
        <div className="mb-5 flex items-center gap-2.5">
          <span className="grid size-9 place-items-center rounded-xl bg-brand text-white"><Orbit className="size-5" /></span>
          <span className="text-[16px] font-semibold tracking-tight">KB Curation</span>
        </div>
        {!ok ? <p className="text-sm text-orange-700">This sign-in link is incomplete. Start again from Claude.</p>
          : error ? <p className="text-sm text-orange-700">{error}</p>
          : !data ? <p className="flex items-center gap-2 text-sm text-muted"><Loader2 className="size-4 animate-spin" /> Checking…</p> : (
          <>
            <h1 className="text-[18px] font-semibold leading-snug">Allow {data.name} to use KB Curation?</h1>
            <p className="mt-2 text-[14px] leading-relaxed text-neutral-700"><b>{data.name}</b> ({data.host}) wants to use {[data.personal_kb && "Personal KB", data.orbit && "Orbit and Worklog"].filter(Boolean).join(" and ")} as <b>{data.user}</b>.</p>
            <ul className="mt-4 space-y-2 text-[13px]">
              {[...(data.personal_kb ? ["Open your Personal KB chats and continue them", "Search and read the sources in your projects", "Save what you add in Claude back to your chats"] : []),
                ...(data.orbit ? ["Read your projects, issues, sprints and where you left off", "Create and change issues, comments and time for you", "Record what you worked on"] : [])].map((x) => (
                <li key={x} className="flex gap-2"><Check className="mt-0.5 size-4 shrink-0 text-emerald-600" />{x}</li>
              ))}
            </ul>
            <p className="mt-4 flex gap-2 rounded-xl bg-subtle px-3 py-2.5 text-[12px] leading-relaxed text-muted">
              <ShieldCheck className="mt-0.5 size-4 shrink-0" />
              It sees only what you can open yourself. What it saves is marked as from Claude. You can revoke it any time by removing the connector in Claude.
            </p>
            {err && <p className="mt-3 text-sm text-orange-700">{err}</p>}
            <div className="mt-6 flex justify-end gap-2">
              <button disabled={!!busy} onClick={() => answer(false)} className="inline-flex h-9 items-center gap-1.5 rounded-[10px] border border-line bg-white px-3.5 text-sm font-medium hover:bg-subtle disabled:opacity-50">
                {busy === "deny" && <Loader2 className="size-3.5 animate-spin" />} Deny
              </button>
              <button disabled={!!busy} onClick={() => answer(true)} className="inline-flex h-9 items-center gap-1.5 rounded-[10px] bg-brand px-3.5 text-sm font-medium text-white hover:bg-brand-dark disabled:opacity-50">
                {busy === "allow" && <Loader2 className="size-3.5 animate-spin" />} Allow
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
