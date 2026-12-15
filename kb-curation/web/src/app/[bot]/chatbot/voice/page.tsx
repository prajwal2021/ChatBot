"use client";
import { Phone, Send, Unlink } from "lucide-react";
import { useState } from "react";
import { useBot } from "@/components/shell";
import { Badge, Button, Card, ErrorNote, inputCls, Label, Loading, Page, PageHeader, useToast } from "@/components/ui";
import { api, useApi } from "@/lib/api";
import { ago, cn } from "@/lib/utils";

type Link = { agent_id: string; agent_name: string; version: number | null; auto: boolean; pushed_by: string; pushed_at: string | null; error: string; behind: boolean };
type State = { available: boolean; published_version: number | null; entries: number; chars: number; link: Link | null };
type Agent = { agent_id: string; name: string };

/** Voice agent: send the version the chatbot reads to the ElevenLabs phone agent, so chat and voice say the same. */
export default function VoicePage() {
  const bot = useBot();
  const toast = useToast();
  const { data: d, error, setData } = useApi<State>(`/api/chatbots/${bot}/voice`);
  const agents = useApi<Agent[]>(d?.available ? `/api/chatbots/${bot}/voice/agents` : null);
  const [pick, setPick] = useState("");
  const [busy, setBusy] = useState("");
  const act = async (what: string, fn: () => Promise<State>, done: string) => {
    setBusy(what);
    try { setData(await fn()); toast(done); }
    catch (e) { toast(e instanceof Error ? e.message : "Couldn't do that", true); }
    finally { setBusy(""); }
  };
  if (error && !d) return <Page><ErrorNote>{error.includes("403") || error.toLowerCase().includes("admin") ? "Only admins can set up the voice agent." : error}</ErrorNote></Page>;
  if (!d) return <Page><Loading /></Page>;
  const l = d.link;
  const chosen = pick || l?.agent_id || "";
  return (
    <Page>
      <PageHeader title="Voice agent" description="Send the knowledge base the chatbot reads to the ElevenLabs phone agent, so the phone and the chat give the same answers." />
      {!d.available && <ErrorNote>ElevenLabs isn&apos;t set up here. Add ELEVENLABS_API_KEY to the backend&apos;s .env: a key that may manage Agents and their knowledge base (the text-to-speech key can&apos;t).</ErrorNote>}
      <Card className="space-y-4 p-5 text-[13px]">
        <div className="flex items-center gap-2">
          <Phone className="size-4 text-neutral-500" />
          <span className="font-medium">{d.published_version ? `Version ${d.published_version} is what the chatbot reads` : "Nothing is published for this chatbot yet"}</span>
          {d.published_version && <span className="text-muted">· {d.entries.toLocaleString()} entries · {d.chars.toLocaleString()} characters</span>}
        </div>
        <div>
          <Label>ElevenLabs agent</Label>
          <div className="flex flex-wrap items-center gap-2">
            <select className={cn(inputCls, "w-auto min-w-64")} value={chosen} disabled={!d.available} onChange={(e) => setPick(e.target.value)} aria-label="ElevenLabs agent">
              <option value="">Choose an agent…</option>
              {l && !agents.data?.some((a) => a.agent_id === l.agent_id) && <option value={l.agent_id}>{l.agent_name || l.agent_id}</option>}
              {agents.data?.map((a) => <option key={a.agent_id} value={a.agent_id}>{a.name}</option>)}
            </select>
            {chosen && chosen !== l?.agent_id && (
              <Button busy={busy === "link"} onClick={() => act("link", () => api<State>(`/api/chatbots/${bot}/voice`, { method: "PUT", body: { agent_id: chosen, auto: false } }), "Agent tied to this knowledge base")}>Use this agent</Button>)}
            {l && <Button onClick={() => { if (confirm("Stop sending to this agent? What it already has stays there.")) { setPick(""); act("unlink", () => api<State>(`/api/chatbots/${bot}/voice`, { method: "DELETE" }), "Untied"); } }}><Unlink className="size-4" /> Untie</Button>}
          </div>
          {agents.error && <p className="mt-1 text-xs text-orange-700">{agents.error}</p>}
        </div>
        {l && (
          <>
            <div className="flex flex-wrap items-center gap-2 border-t border-line pt-4">
              {l.version ? <Badge tone={l.behind ? "amber" : "green"}>{l.behind ? `The agent has version ${l.version}` : `The agent has version ${l.version}, the latest`}</Badge> : <Badge>Nothing sent yet</Badge>}
              {l.pushed_at && <span className="text-muted">sent {ago(l.pushed_at)} by {l.pushed_by}</span>}
            </div>
            {l.error && <ErrorNote>The last send didn&apos;t work: {l.error}</ErrorNote>}
            <div className="flex flex-wrap items-center gap-4">
              <Button variant="primary" busy={busy === "send"} disabled={!d.available || !d.published_version}
                onClick={() => { if (confirm(`Send version ${d.published_version} to “${l.agent_name || l.agent_id}”? The phone agent starts answering from it.`)) act("send", () => api<State>(`/api/chatbots/${bot}/voice/send`, { body: {} }), "Sent to the voice agent"); }}>
                <Send className="size-4" /> Send version {d.published_version} to the agent</Button>
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={l.auto} disabled={busy === "auto" || !d.available}
                  onChange={(e) => act("auto", () => api<State>(`/api/chatbots/${bot}/voice`, { method: "PUT", body: { agent_id: l.agent_id, auto: e.target.checked } }), e.target.checked ? "Every new version will be sent" : "New versions wait for you to send them")} />
                Send every new version on its own
              </label>
            </div>
            <p className="text-xs text-muted">The version goes up as one knowledge base document and takes the place of the one sent before. Documents other people attached to the agent in ElevenLabs are left alone.</p>
          </>
        )}
      </Card>
    </Page>
  );
}
