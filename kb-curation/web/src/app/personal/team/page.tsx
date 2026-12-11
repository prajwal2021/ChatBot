"use client";
import { ArrowLeft, Briefcase, Check, ChevronDown, Loader2, MessageSquarePlus, Send, Trash2, UserRound, Users } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { api, useApi } from "@/lib/api";
import { Avatar, Button, ErrorNote, Loading, Modal, ToastProvider, useToast } from "@/components/ui";
import { ago, cn } from "@/lib/utils";
import { Answer, type Cite } from "../answer";
import { Bar, PK_OFF, type Me } from "../bar";

/* Team KB: ask about the Personal KB work of one dev team member, a role group, or everyone. Answers come from every
   project they own or are in, private ones included. Chats are private to whoever asked, and each stays about who it
   was started about. */

type Person = { id: number; name: string; team_role: "member" | "manager" };
type TeamChat = { id: number; title: string; about: string; label: string; updated_at: string };
type Msg = { id: number; role: "user" | "assistant"; content: string; citations: Cite[] };

const T = "/api/personal/team";
const NOT_TEAM = "Team KB is for the dev team.";
const GROUPS = [["everyone", "Everyone"], ["manager", "Managers"], ["member", "Team members"]] as const;
const GROUP_ICON = { everyone: Users, manager: Briefcase, member: UserRound };
const ROLE = { member: "team member", manager: "manager" };

export default function TeamPage() {
  return <ToastProvider><Team /></ToastProvider>;
}

function Team() {
  const toast = useToast();
  const me = useApi<Me>("/api/me");
  const people = useApi<Person[]>(`${T}/people`);
  const chats = useApi<TeamChat[]>(people.data ? `${T}/chats` : null);
  const [about, setAbout] = useState("everyone");
  const scope = useApi<{ projects: number; files: number }>(people.data ? `${T}/scope?about=${encodeURIComponent(about)}` : null);
  const [chat, setChat] = useState<TeamChat | null>(null);        // the chat on screen; null: a new one
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [question, setQuestion] = useState("");
  const [asking, setAsking] = useState(false);
  const [cite, setCite] = useState<Cite | null>(null);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [msgs.length, asking]);

  const loadChat = async (cid: number) => {
    if (asking) return;
    try {
      const c = await api<TeamChat & { messages: Msg[] }>(`${T}/chats/${cid}`);
      setChat(c); setMsgs(c.messages); setAbout(c.about);
    } catch (e) { toast((e as Error).message, true); }
  };
  const newChat = () => { if (asking) return; setChat(null); setMsgs([]); };
  const dropChat = async (cid: number) => {
    if (!window.confirm("Delete this chat? This cannot be undone.")) return;
    try { await api(`${T}/chats/${cid}`, { method: "DELETE" }); if (cid === chat?.id) newChat(); chats.reload(); } catch (e) { toast((e as Error).message, true); }
  };
  const ask = async () => {
    const q = question.trim();
    if (!q || asking) return;
    setQuestion(""); setAsking(true);
    setMsgs((m) => [...m, { id: -Date.now(), role: "user", content: q, citations: [] }]);
    try {
      const r = await api<{ chat: TeamChat; message: Msg }>(`${T}/ask`, { body: { about, question: q, chat_id: chat?.id ?? null } });
      setChat(r.chat); setMsgs((m) => [...m, r.message]); chats.reload();
    } catch (e) { toast((e as Error).message, true); setMsgs((m) => m.slice(0, -1)); setQuestion(q); } finally { setAsking(false); }
  };

  const who = about.startsWith("user:") ? people.data?.find((p) => `user:${p.id}` === about)?.name : GROUPS.find(([v]) => v === about)?.[1];
  if (people.error && !people.data) {
    const off = people.error === PK_OFF || people.error === NOT_TEAM;
    return (
      <div className="flex h-full flex-col bg-subtle">
        <Bar me={me.data} />
        <div className="mx-auto mt-16 max-w-md px-6 text-center">
          {off ? <p className="text-sm text-muted">{people.error} Ask an admin if you need it.</p> : <ErrorNote>{people.error}</ErrorNote>}
          <Link href="/personal" className="mt-4 inline-block text-sm font-medium underline">Back to Personal KB</Link>
        </div>
      </div>
    );
  }
  return (
    <div className="flex h-full flex-col bg-subtle">
      <Bar me={me.data} />
      {!people.data ? <Loading /> : (
        <div className="grid min-h-0 flex-1 grid-cols-[260px_minmax(0,1fr)] gap-4 p-4">
          <aside className="flex min-h-0 flex-col overflow-hidden rounded-2xl border border-line bg-white">
            <div className="space-y-2 border-b border-line p-3">
              <Link href="/personal" className="flex items-center gap-1.5 px-1 text-xs text-muted hover:text-ink"><ArrowLeft className="size-3.5" /> Personal KB</Link>
              <Button className="w-full" onClick={newChat}><MessageSquarePlus className="size-4" /> New chat</Button>
            </div>
            <p className="px-4 pb-1 pt-3 text-[11px] font-semibold uppercase tracking-wide text-muted">Your team chats</p>
            <div className="scroll-thin min-h-0 flex-1 overflow-y-auto px-2 pb-2">
              {!chats.data?.length ? <p className="px-3 py-4 text-center text-xs text-muted">No chats yet.</p> : chats.data.map((c) => (
                <div key={c.id} className={cn("group flex items-center gap-1 rounded-lg px-2 py-1.5 hover:bg-neutral-100", c.id === chat?.id && "bg-neutral-100")}>
                  <button className="min-w-0 flex-1 text-left" onClick={() => loadChat(c.id)}>
                    <span className="block truncate text-[13px] font-medium">{c.title}</span>
                    <span className="block truncate text-xs text-muted">{c.label} · {ago(c.updated_at)}</span>
                  </button>
                  <button aria-label={`Delete chat ${c.title}`} onClick={() => dropChat(c.id)} className="rounded-md p-1 text-neutral-400 opacity-0 hover:bg-white hover:text-brand focus:opacity-100 group-hover:opacity-100"><Trash2 className="size-3.5" /></button>
                </div>
              ))}
            </div>
            <p className="border-t border-line px-4 py-2.5 text-[11px] text-muted">Only you see your team chats.</p>
          </aside>

          <section className="flex min-h-0 flex-col overflow-hidden rounded-2xl border border-line bg-white">
            <div className="flex flex-wrap items-center gap-3 border-b border-line px-5 py-3">
              <span className="text-[13px] text-muted">Ask about</span>
              <AboutPicker value={about} people={people.data} meId={me.data?.id} disabled={chat !== null || asking} onChange={setAbout} />
              {/* Replaced by AboutPicker (the plain dropdown):
              <label htmlFor="about" className="text-[13px] text-muted">Ask about</label>
              <select id="about" className={cn(inputCls, "w-64 font-medium")} value={about} disabled={chat !== null || asking} onChange={(e) => setAbout(e.target.value)}
                title={chat ? "A chat stays about who it was started about. Start a new chat to ask about someone else." : undefined}>
                <optgroup label="Groups">{GROUPS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</optgroup>
                <optgroup label="People">
                  {people.data.map((p) => <option key={p.id} value={`user:${p.id}`}>{p.name}{p.id === me.data?.id ? " (you)" : ""} · {ROLE[p.team_role]}</option>)}
                </optgroup>
              </select>
              */}
              {chat && <button className="text-xs font-medium underline" onClick={newChat}>New chat to change</button>}
              <span className="ml-auto text-xs text-muted">
                {scope.error ? scope.error : scope.data ? `Searching ${scope.data.projects} ${scope.data.projects === 1 ? "project" : "projects"} · ${scope.data.files} ${scope.data.files === 1 ? "file" : "files"}` : ""}
              </span>
            </div>

            <div className="scroll-thin min-h-0 flex-1 overflow-y-auto px-5 py-5">
              {msgs.length === 0 ? (
                <div className="mx-auto max-w-lg pt-16 text-center">
                  <div className="mx-auto flex size-11 items-center justify-center rounded-2xl bg-ink text-white"><Users className="size-5" /></div>
                  <h3 className="mt-4 text-lg font-semibold tracking-tight">Team KB</h3>
                  <p className="mt-1.5 text-sm text-muted">Ask about the work of {who ?? "the dev team"}. Answers come from their Personal KB projects, private ones included, and every fact shows who added the file it came from.</p>
                </div>
              ) : (
                <div className="mx-auto max-w-3xl space-y-5">
                  {msgs.map((m) => m.role === "user" ? (
                    <div key={m.id} className="flex justify-end"><p className="max-w-[80%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-ink px-4 py-2.5 text-sm text-white">{m.content}</p></div>
                  ) : (
                    <div key={m.id}>
                      <div className="rounded-2xl rounded-bl-md border border-line bg-subtle px-4 py-3 text-sm leading-relaxed"><Answer text={m.content} cites={m.citations} onCite={setCite} /></div>
                      {m.citations.length > 0 && <div className="mt-2 flex flex-wrap gap-1.5">
                        {m.citations.map((c) => (
                          <button key={c.n} onClick={() => setCite(c)} title={c.snippet.slice(0, 300)} className="flex max-w-[340px] items-center gap-1.5 rounded-full border border-line bg-white px-2.5 py-1 text-xs hover:border-neutral-400">
                            <span className="flex size-4 shrink-0 items-center justify-center rounded-full bg-ink text-[10px] font-semibold text-white">{c.n}</span>
                            <span className="truncate">{c.title}<span className="text-muted"> · added by {c.by} · {c.project}</span></span>
                          </button>
                        ))}
                      </div>}
                    </div>
                  ))}
                  {asking && <p className="flex items-center gap-2 text-sm text-muted"><Loader2 className="size-4 animate-spin" /> Searching {who}&apos;s work…</p>}
                  <div ref={end} />
                </div>
              )}
            </div>

            <div className="border-t border-line p-4">
              <div className="mx-auto flex max-w-3xl items-end gap-2 rounded-2xl border border-line bg-white p-2 focus-within:border-neutral-400">
                <textarea rows={1} value={question} onChange={(e) => setQuestion(e.target.value)} placeholder={`Ask about ${who ?? "the dev team"}'s work`} aria-label="Question"
                  onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(); } }}
                  className="max-h-40 min-h-9 flex-1 resize-none bg-transparent px-2 py-1.5 text-sm outline-none placeholder:text-neutral-400" />
                <Button variant="primary" busy={asking} disabled={!question.trim()} onClick={ask} aria-label="Ask"><Send className="size-4" /></Button>
              </div>
            </div>
          </section>
        </div>
      )}
      {cite && (
        <Modal title={cite.title} onClose={() => setCite(null)} width="max-w-lg">
          <p className="mb-2 text-xs text-muted">Added by {cite.by} · {cite.project}</p>
          <p className="whitespace-pre-wrap rounded-xl bg-subtle px-3 py-2.5 text-sm leading-relaxed">{cite.snippet}</p>
          <p className="mt-2 text-xs text-muted">Only the passage is shown here. Ask {cite.by} for the whole file.</p>
        </Modal>
      )}
    </div>
  );
}

/** "Ask about": groups with how many people they cover, then each person with their avatar and role. Closes on a pick,
    a click outside, or Escape. Locked while a chat is open: a chat stays about who it was started about. */
function AboutPicker({ value, people, meId, disabled, onChange }: { value: string; people: Person[]; meId?: number; disabled: boolean; onChange: (v: string) => void }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const out = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    window.addEventListener("mousedown", out);
    window.addEventListener("keydown", esc);
    return () => { window.removeEventListener("mousedown", out); window.removeEventListener("keydown", esc); };
  }, [open]);
  const count = { everyone: people.length, manager: people.filter((p) => p.team_role === "manager").length, member: people.filter((p) => p.team_role === "member").length };
  const person = people.find((p) => `user:${p.id}` === value);
  const group = GROUPS.find(([v]) => v === value);
  const pick = (v: string) => { onChange(v); setOpen(false); };
  const row = (on: boolean) => cn("flex w-full items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-left text-[13px] hover:bg-neutral-100", on && "bg-neutral-100 font-medium");
  const Icon = group ? GROUP_ICON[group[0]] : Users;
  return (
    <div ref={box} className="relative">
      <button type="button" disabled={disabled} onClick={() => setOpen((o) => !o)} aria-haspopup="true" aria-expanded={open}
        title={disabled ? "A chat stays about who it was started about. Start a new chat to ask about someone else." : undefined}
        className="flex h-9 w-72 items-center gap-2.5 rounded-[10px] border border-line bg-white px-2.5 text-left text-sm hover:border-neutral-300 disabled:cursor-not-allowed disabled:opacity-60">
        {person ? <Avatar id={person.id} name={person.name} className="size-6 text-[10px]" /> : <span className="flex size-6 items-center justify-center rounded-full bg-neutral-100"><Icon className="size-3.5" /></span>}
        <span className="min-w-0 flex-1 truncate font-medium">{person ? `${person.name}${person.id === meId ? " (you)" : ""}` : group?.[1] ?? "Someone who left"}</span>
        {person && <span className="text-xs text-muted">{ROLE[person.team_role]}</span>}
        <ChevronDown className={cn("size-4 text-muted transition-transform", open && "rotate-180")} />
      </button>
      {open && (
        <div className="rise absolute left-0 top-full z-30 mt-1 max-h-96 w-80 overflow-y-auto rounded-xl border border-line bg-white p-1 shadow-lg">
          {GROUPS.map(([v, label]) => {
            const G = GROUP_ICON[v];
            return (
              <button key={v} type="button" onClick={() => pick(v)} className={row(value === v)}>
                <span className="flex size-6 items-center justify-center rounded-full bg-neutral-100"><G className="size-3.5" /></span>
                <span className="flex-1">{label}</span>
                <span className="text-xs tabular-nums text-muted">{count[v]} {count[v] === 1 ? "person" : "people"}</span>
                {value === v ? <Check className="size-3.5" /> : <span className="size-3.5" />}
              </button>
            );
          })}
          <div className="my-1 border-t border-line" />
          <p className="px-2.5 pb-1 pt-0.5 text-[11px] font-semibold uppercase tracking-wide text-muted">People</p>
          {people.map((p) => (
            <button key={p.id} type="button" onClick={() => pick(`user:${p.id}`)} className={row(value === `user:${p.id}`)}>
              <Avatar id={p.id} name={p.name} className="size-6 text-[10px]" />
              <span className="min-w-0 flex-1 truncate">{p.name}{p.id === meId && <span className="text-muted"> (you)</span>}</span>
              <span className="text-xs text-muted">{ROLE[p.team_role]}</span>
              {value === `user:${p.id}` ? <Check className="size-3.5" /> : <span className="size-3.5" />}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
