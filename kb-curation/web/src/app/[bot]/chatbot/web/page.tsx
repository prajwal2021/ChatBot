"use client";
import { CheckCircle2, Circle, ExternalLink, Loader2, MessageSquareText } from "lucide-react";
import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { useBot } from "@/components/shell";
import { Badge, Button, Card, ErrorNote, inputCls, Label, Loading, Page, PageHeader, useToast } from "@/components/ui";
import { api, useApi } from "@/lib/api";
import { ago, cn } from "@/lib/utils";

type Agent = {
  display_name: string; tagline: string; greeting: string; covers: string; contact_phone: string; contact_email: string; contact_url: string;
  suggestions: string[]; enabled: boolean; created_by?: string; created_at?: string; updated_at?: string;
};
type Fresh = { state?: string; message?: string; chatbot_version: number | null; published_version: number | null; loaded_at: string | null };
type State = {
  key: string; name: string; builtin: boolean; direct: boolean; agent: Agent | null; feed_ready: boolean; feed_on: boolean; published: number;
  version: number | null; entries: number; kb_chars: number; full_kb: boolean; url: string | null; live: boolean; freshness: Fresh | null; is_admin: boolean;
};

const EMPTY: Agent = { display_name: "", tagline: "", greeting: "", covers: "", contact_phone: "", contact_email: "", contact_url: "", suggestions: ["", "", "", ""], enabled: true };

/** Web chatbot: spin up the chatbot that answers from this knowledge base, and follow it from articles to live. */
export default function WebChatbotPage() {
  const bot = useBot();
  const toast = useToast();
  const { data: d, error, setData } = useApi<State>(`/api/chatbots/${bot}/web-agent`, 10000);
  const [f, setF] = useState<Agent | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    // the form starts from what is saved (or a suggestion from the KB's name), once
    // eslint-disable-next-line react-hooks/set-state-in-effect -- filled once when the state first arrives
    if (d && !f) setF(d.agent ? { ...d.agent, suggestions: [...d.agent.suggestions, "", "", "", ""].slice(0, 4) } : { ...EMPTY, display_name: d.name });
  }, [d, f]);

  if (error && !d) return <Page><ErrorNote>{error}</ErrorNote></Page>;
  if (!d || !f) return <Page><Loading /></Page>;
  const a = d.agent;
  const set = (k: keyof Agent, v: string | boolean) => setF({ ...f, [k]: v });
  const save = async (enabled = f.enabled) => {
    setBusy(true);
    try {
      const s = await api<State>(`/api/chatbots/${bot}/web-agent`, { method: "PUT", body: { ...f, enabled, suggestions: f.suggestions.filter((x) => x.trim()) } });
      setData(s);
      setF({ ...f, enabled });
      toast(!a ? "Chatbot created" : enabled !== a.enabled ? (enabled ? "Chatbot turned on" : "Chatbot turned off") : "Saved");
    } catch (e) { toast((e as Error).message, true); } finally { setBusy(false); }
  };

  const fr = d.freshness;
  const releasePage = d.direct ? `/${bot}/servicenow/publish` : `/${bot}/chatbot/publish`;
  const loaded = fr?.chatbot_version ?? null;
  const steps: { done: boolean; busy?: boolean; title: string; note: ReactNode }[] = [
    { done: d.published > 0, title: "Articles in the knowledge base",
      note: d.published ? <>{d.published} published. <Link href={`/${bot}/servicenow/kb`} className="underline">Knowledge base</Link></> : <>Write or copy articles and publish them. <Link href={`/${bot}/servicenow/kb`} className="underline">Knowledge base</Link></> },
    { done: d.version !== null, title: d.direct ? "A release" : "A published chatbot KB version",
      note: d.version !== null ? <>Version {d.version}, {d.entries} {d.direct ? "articles" : "entries"} the chatbot can read{d.full_kb ? "" : " (large: answered from the best-matching articles)"}.</> : d.direct ? <>Release a version so the chatbot has something to read. <Link href={releasePage} className="underline">Release</Link></>
        : <>Approve its entries in <Link href={`/${bot}/chatbot/review`} className="underline">Chatbot review</Link>, then run the <Link href={`/${bot}/chatbot/checks`} className="underline">release check</Link> and publish.</> },
    { done: d.builtin || !!a?.enabled, title: "The chatbot",
      note: d.builtin ? "Built into the chatbot server." : a ? (a.enabled ? <>“{a.display_name}”, set up by {a.created_by}.</> : "Set up, but turned off.") : "Fill in the form below." },
    { done: d.feed_on, title: "Linked to this knowledge base",
      note: d.feed_on ? "It answers from the latest version, picked up within a minute of each one." : !d.feed_ready ? "The feed isn't set up on this server (CHATBOT_FEED_TOKEN)."
        : d.builtin ? <>Turned on with the switch on <Link href={releasePage} className="underline">{d.direct ? "Release" : "Publish"}</Link>.</> : "Happens by itself at the first version once the chatbot is set up." },
    { done: d.live && loaded !== null && loaded === d.version, busy: fr?.state === "loading", title: "Live",
      note: d.live ? <>The chatbot has version {loaded}{fr?.loaded_at ? `, loaded ${ago(fr.loaded_at)}` : ""}.{loaded !== d.version && fr?.message ? ` ${fr.message}` : ""}</> : fr?.message || "Not yet." },
  ];

  return (
    <Page>
      <PageHeader title="Web chatbot" description="A chatbot on the web that answers from this knowledge base: set it up here, and it goes live without any code change." />
      <div className="grid grid-cols-[minmax(0,1fr)_320px] items-start gap-6">
        <div className="min-w-0 space-y-6">
          {d.builtin ? (
            <Card className="p-5 text-[13px]">
              <p><b>{d.name}</b> has a chatbot built into the chatbot server. Its name, greeting and rules are set there, so they aren&apos;t changed here.</p>
            </Card>
          ) : !d.is_admin ? (
            <Card className="p-5 text-[13px]">{a ? <p><b>{a.display_name}</b>: {a.tagline || a.covers || "no description"}</p> : <p>No chatbot is set up for this knowledge base yet. An admin or the owner of this knowledge base can set one up here.</p>}</Card>
          ) : (
            <Card className="space-y-4 p-5 text-[13px]">
              <div className="flex items-center gap-2">
                <MessageSquareText className="size-4 text-neutral-500" />
                <span className="font-medium">{a ? "Its settings" : "Set up the chatbot"}</span>
                {a && <Badge tone={a.enabled ? "green" : "neutral"} dot>{a.enabled ? "On" : "Off"}</Badge>}
              </div>
              <Field label="Name" hint="Shown at the top of the chat, e.g. “Career Learning Academy”.">
                <input className={inputCls} value={f.display_name} onChange={(e) => set("display_name", e.target.value)} />
              </Field>
              <Field label="What it helps with" hint="In plain words. It becomes the chatbot's rules: it only answers about this.">
                <textarea className={cn(inputCls, "h-20 py-2")} placeholder="e.g. Career Learning Academy courses, enrollment, costs and schedules" value={f.covers} onChange={(e) => set("covers", e.target.value)} />
              </Field>
              <Field label="Line under the welcome heading" hint="Optional.">
                <input className={inputCls} placeholder="e.g. Ask about courses, enrollment and costs." value={f.tagline} onChange={(e) => set("tagline", e.target.value)} />
              </Field>
              <Field label="Greeting" hint="Its answer to “hi”. Optional.">
                <input className={inputCls} placeholder="e.g. Hello! I can help with the Career Learning Academy. What would you like to know?" value={f.greeting} onChange={(e) => set("greeting", e.target.value)} />
              </Field>
              <div>
                <Label>Contact for a person <span className="font-normal text-muted">(optional; otherwise only contacts in the articles are given)</span></Label>
                <div className="grid grid-cols-3 gap-2">
                  <input aria-label="Phone" className={inputCls} placeholder="Phone" value={f.contact_phone} onChange={(e) => set("contact_phone", e.target.value)} />
                  <input aria-label="Email" className={inputCls} placeholder="Email" value={f.contact_email} onChange={(e) => set("contact_email", e.target.value)} />
                  <input aria-label="Web address" className={inputCls} placeholder="https://…" value={f.contact_url} onChange={(e) => set("contact_url", e.target.value)} />
                </div>
              </div>
              <div>
                <Label>Starter questions <span className="font-normal text-muted">(shown on an empty chat; optional)</span></Label>
                <div className="grid grid-cols-2 gap-2">
                  {f.suggestions.map((q, i) => (
                    <input key={i} aria-label={`Starter question ${i + 1}`} className={inputCls} placeholder={`Question ${i + 1}`} value={q}
                      onChange={(e) => setF({ ...f, suggestions: f.suggestions.map((x, j) => (j === i ? e.target.value : x)) })} />
                  ))}
                </div>
              </div>
              <div className="flex items-center gap-2 border-t border-line pt-4">
                <Button variant="primary" busy={busy} disabled={f.display_name.trim().length < 2} onClick={() => save(a ? f.enabled : true)}>{a ? "Save changes" : "Create chatbot"}</Button>
                {a && <Button busy={busy} onClick={() => { if (a.enabled && !confirm("Turn the chatbot off? Its page stops answering within a minute.")) return; save(!a.enabled); }}>{a.enabled ? "Turn off" : "Turn on"}</Button>}
                {a?.updated_at && <span className="text-xs text-muted">Saved {ago(a.updated_at)}</span>}
              </div>
            </Card>
          )}
        </div>

        <Card className="p-5">
          <p className="text-[11px] font-medium uppercase tracking-wider text-muted">From knowledge base to chatbot</p>
          <ol className="mt-3 space-y-3">
            {steps.map((s, i) => (
              <li key={i} className="flex gap-2.5 text-[13px]">
                {s.busy ? <Loader2 className="mt-0.5 size-4 shrink-0 animate-spin text-blue-600" /> : s.done ? <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-emerald-600" /> : <Circle className="mt-0.5 size-4 shrink-0 text-neutral-300" />}
                <span><b className="block">{i + 1}. {s.title}</b><span className="text-muted">{s.note}</span></span>
              </li>
            ))}
          </ol>
          {d.url && (d.builtin || a?.enabled) && (
            <a href={d.url} target="_blank" rel="noreferrer" className={cn("mt-4 flex items-center justify-center gap-1.5 rounded-[10px] border px-3 py-2 text-[13px] font-medium",
              d.live ? "border-emerald-300 text-emerald-800 hover:bg-emerald-50" : "border-line text-neutral-500 hover:bg-subtle")}>
              <ExternalLink className="size-3.5" /> {d.live ? "Open the chatbot" : "The chatbot's address"}
            </a>
          )}
          {d.url && <p className="mt-2 break-all text-center text-xs text-muted">{d.url}</p>}
        </Card>
      </div>
    </Page>
  );
}

function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <div>
      <Label>{label}</Label>
      {children}
      {hint && <p className="mt-1 text-xs text-muted">{hint}</p>}
    </div>
  );
}
