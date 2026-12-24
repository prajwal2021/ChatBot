"use client";
/* How conversations get into Atlas: Claude Code by itself (the sync hook), claude.ai and Claude Desktop through the
   connector, an export of everything so far, or a paste. And the ask drawer: questions answered from the memory. */
import { ArrowUp, Check, ClipboardPaste, Copy, FileUp, Loader2, MessageSquare, Sparkles, Terminal, UserPlus, Users, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { API, api, useApi } from "@/lib/api";
import { cn, plural } from "@/lib/utils";
import { Switch, useToast } from "@/components/ui";
import { RichMarkdown, type CiteRef } from "@/components/chat/markdown";
import { day, type Cite, type Graph, type Spot } from "@/lib/atlas";

const BASE = "/api/personal/atlas";
export const PREFERENCE = "I use the Atlas connector as my long-term memory. At the start of every conversation about my work, call atlas_recall with what it is about and go by what it returns. Keep the conversation with atlas_save (the turns word for word, never summarised): whenever something is decided or finished, about every ten turns, and before we finish.";

function CopyBox({ text, label, mono = true }: { text: string; label: string; mono?: boolean }) {
  const [done, setDone] = useState(false);
  return (
    <div className="flex items-start gap-2 rounded-xl border border-line bg-subtle p-2.5">
      <p className={cn("min-w-0 flex-1 break-words text-[12.5px] leading-relaxed text-neutral-800", mono && "font-mono text-[12px]")}>{text}</p>
      <button type="button" aria-label={`Copy ${label}`} onClick={() => { navigator.clipboard.writeText(text); setDone(true); setTimeout(() => setDone(false), 1500); }}
        className="grid size-7 shrink-0 place-items-center rounded-lg border border-line bg-white text-neutral-600 hover:border-neutral-400">{done ? <Check className="size-3.5 text-emerald-600" /> : <Copy className="size-3.5" />}</button>
    </div>
  );
}

const Card = ({ icon: Icon, title, tag, children }: { icon: typeof Terminal; title: string; tag: string; children: React.ReactNode }) => (
  <section className="rounded-2xl border border-line bg-white p-5">
    <div className="flex items-center gap-2.5">
      <span className="grid size-8 place-items-center rounded-xl bg-neutral-100"><Icon className="size-4 text-neutral-700" /></span>
      <h3 className="text-[15px] font-semibold tracking-tight">{title}</h3>
      <span className="ml-auto rounded-full bg-neutral-100 px-2 py-0.5 text-[11px] font-medium text-neutral-600">{tag}</span>
    </div>
    <div className="mt-3 space-y-3 text-[13px] leading-relaxed text-neutral-700">{children}</div>
  </section>
);

export function Connect({ g, reload }: { g: Graph; reload: () => void }) {
  const toast = useToast();
  const info = useApi<{ mcp_url: string; install: string }>(`${BASE}/connect`);
  const [token, setToken] = useState<string | null>(null);
  const [busy, setBusy] = useState("");
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [paste, setPaste] = useState({ title: "", text: "" });
  const file = useRef<HTMLInputElement>(null);
  const run = async (what: string, fn: () => Promise<unknown>, done?: string) => {
    setBusy(what);
    try { await fn(); reload(); if (done) toast(done); } catch (e) { toast((e as Error).message, true); } finally { setBusy(""); }
  };
  const upload = (f: File) => run("import", async () => {
    const body = new FormData();
    body.append("file", f);
    const r = await fetch(`${API}${BASE}/import`, { method: "POST", body, credentials: "include" });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail ?? `The upload failed (${r.status}).`);
    const out = await r.json();
    toast(`${plural(out.added, "new conversation")} found${out.updated ? `, ${out.updated} grew` : ""}. Pick which to bring into the map.`);
  });
  const read = (everything: boolean) => run("read", async () => { await api(`${BASE}/read`, { body: everything ? { everything: true } : { ids: [...picked] } }); setPicked(new Set()); }, "They are being read now. The map fills in as each one finishes.");
  return (
    <div className="scroll-thin h-full overflow-y-auto bg-[#fbfbfa]">
      <div className="mx-auto grid max-w-5xl gap-4 px-5 py-6 lg:grid-cols-2">
        <Card icon={Terminal} title="Claude Code" tag="Automatic">
          <p>Every Claude Code session on your computer is sent to Atlas as it happens and when it ends: what you and Claude wrote, and which files each tool touched (never tool output or file contents). A new session in the same folder starts with where the last one left off.</p>
          <Switch on={!!g.settings?.capture_code} onChange={(on) => run("capture", () => api(`${BASE}/settings`, { method: "PUT", body: { capture_code: on } }))} label="Keep my Claude Code sessions" hint="Off: sessions the hook sends are not kept." />
          <p className="font-medium text-ink">Install the hook once (it also adds the connector to Claude Code):</p>
          {token ? <CopyBox label="the install command" text={(info.data?.install ?? "").replace("<token>", token)} />
            : <button type="button" disabled={!!busy} onClick={() => run("token", async () => setToken((await api<{ token: string }>(`${BASE}/token`, { method: "POST" })).token))} className="rounded-xl border border-line bg-white px-3 py-2 text-[13px] font-medium hover:border-neutral-400">Create a key and show the command</button>}
          {token && <p className="text-[12px] text-neutral-500">The key is shown once. Run the command in a terminal; it changes <span className="font-mono">~/.claude/settings.json</span> (a backup is made).</p>}
        </Card>

        <Card icon={MessageSquare} title="claude.ai and Claude Desktop" tag="Through the connector">
          <p>Add this address as a custom connector (Settings → Connectors → Add custom connector) and sign in. Claude can then recall your memory and keep each chat.</p>
          <CopyBox label="the connector address" text={info.data?.mcp_url ?? "…"} />
          <p>A connector cannot receive a chat by itself: Claude sends it when it follows an instruction. To make that the rule in every chat, paste this into <span className="font-medium text-ink">Settings → Profile → personal preferences</span> (or into a Claude project’s instructions):</p>
          <CopyBox label="the instruction" text={PREFERENCE} mono={false} />
          <p className="text-[12px] text-neutral-500">Claude follows it most of the time, not every time. For a complete copy, import your export now and then: conversations already here only grow, nothing is doubled.</p>
        </Card>

        <Card icon={FileUp} title="Everything so far" tag="Import">
          <p>In claude.ai: Settings → Privacy → Export data. Upload the .zip you get by email (or its conversations.json). The conversations wait here until you pick which to bring into the map; each one you pick is read by the AI.</p>
          <input ref={file} type="file" accept=".zip,.json,application/zip,application/json" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; if (f) upload(f); e.target.value = ""; }} />
          <button type="button" disabled={!!busy} onClick={() => file.current?.click()} className="flex items-center gap-2 rounded-xl border border-line bg-white px-3 py-2 text-[13px] font-medium hover:border-neutral-400">
            {busy === "import" ? <Loader2 className="size-3.5 animate-spin" /> : <FileUp className="size-3.5" />} Upload an export
          </button>
          {!!g.waiting.length && (
            <div className="rounded-xl border border-line">
              <div className="flex items-center gap-2 border-b border-line px-3 py-2">
                <span className="text-[12.5px] font-medium text-ink">{plural(g.waiting.length, "conversation")} waiting</span>
                <button type="button" disabled={!!busy || !picked.size} onClick={() => read(false)} className="ml-auto rounded-lg bg-ink px-2.5 py-1 text-[12px] font-medium text-white disabled:opacity-40">Bring in {picked.size || ""} picked</button>
                <button type="button" disabled={!!busy} onClick={() => read(true)} className="rounded-lg border border-line px-2.5 py-1 text-[12px] font-medium hover:border-neutral-400">All {g.waiting.length}</button>
                <button type="button" disabled={!!busy} title="Remove the waiting conversations" onClick={() => window.confirm(`Remove the ${g.waiting.length} waiting conversations? The ones already in the map stay.`) && run("drop", () => api(`${BASE}/waiting/drop`, { body: { everything: true } }))} className="text-[12px] text-neutral-500 hover:text-brand">Clear</button>
              </div>
              <div className="scroll-thin max-h-72 overflow-y-auto">
                {g.waiting.map((w) => (
                  <label key={w.id} className="flex cursor-pointer items-center gap-2.5 border-b border-line px-3 py-1.5 last:border-b-0 hover:bg-neutral-50">
                    <input type="checkbox" className="accent-black" checked={picked.has(w.id)} onChange={() => setPicked((s) => { const n = new Set(s); if (n.has(w.id)) n.delete(w.id); else n.add(w.id); return n; })} />
                    <span className="min-w-0 flex-1 truncate text-[12.5px] text-ink">{w.title}</span>
                    <span className="shrink-0 text-[11px] text-neutral-400">{w.claude_project ? `${w.claude_project} · ` : ""}{day(w.last_at)} · {plural(w.messages, "message")}</span>
                  </label>
                ))}
              </div>
            </div>
          )}
        </Card>

        <Sharing />

        <Card icon={ClipboardPaste} title="One conversation" tag="Paste">
          <p>Copy a chat (or notes from a meeting, a call, anything you want remembered) and paste it. Lines starting with “Person:” and “Claude:” are shown as a conversation.</p>
          <input value={paste.title} onChange={(e) => setPaste({ ...paste, title: e.target.value })} placeholder="Title (optional)" aria-label="Title" className="h-9 w-full rounded-xl border border-line px-3 text-[13px] outline-none focus:border-neutral-400" />
          <textarea value={paste.text} onChange={(e) => setPaste({ ...paste, text: e.target.value })} placeholder="Paste the conversation here" aria-label="The conversation" rows={5} className="scroll-thin w-full resize-y rounded-xl border border-line px-3 py-2 text-[13px] outline-none focus:border-neutral-400" />
          <button type="button" disabled={!!busy || paste.text.trim().length < 20} onClick={() => run("paste", async () => { await api(`${BASE}/threads`, { body: paste }); setPaste({ title: "", text: "" }); }, "Kept. It is being read now.")} className="rounded-xl bg-ink px-3 py-2 text-[13px] font-medium text-white hover:bg-neutral-800 disabled:opacity-40">Add to Atlas</button>
        </Card>
      </div>
    </div>
  );
}

type Turn = { q: string; a?: string; cites?: Cite[]; error?: string };

/** Ask your memory: answered only from what Atlas kept, each fact with the conversation it came from. */
export function Ask({ g, of = "", projectId, onSpot, onClose }: { g: Graph; of?: string; projectId: number | null; onSpot: (s: Spot) => void; onClose: () => void }) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  const project = g.projects.find((p) => p.id === projectId);
  useEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [turns, busy]);
  useEffect(() => { const h = (e: KeyboardEvent) => e.key === "Escape" && onClose(); window.addEventListener("keydown", h); return () => window.removeEventListener("keydown", h); }, [onClose]);
  const send = async (question: string) => {
    if (!question.trim() || busy) return;
    const history = turns.filter((t) => t.a).flatMap((t) => [{ role: "user", content: t.q }, { role: "assistant", content: t.a! }]);
    setTurns((t) => [...t, { q: question.trim() }]);
    setQ("");
    setBusy(true);
    try {
      const out = await api<{ answer: string; cites: Cite[] }>(`${BASE}/ask${of ? `?of=${of}` : ""}`, { body: { question: question.trim(), project_id: projectId, history } });
      setTurns((t) => t.map((x, n) => (n === t.length - 1 ? { ...x, a: out.answer, cites: out.cites } : x)));
    } catch (e) {
      setTurns((t) => t.map((x, n) => (n === t.length - 1 ? { ...x, error: (e as Error).message } : x)));
    } finally { setBusy(false); }
  };
  const starters = project ? [`Where did I leave off on ${project.name}?`, `What have we decided on ${project.name}, and why?`, `What is still open on ${project.name}?`]
    : ["What was I working on last week?", "What decisions did I make recently, and why?", "What is still open across my projects?"];
  return (
    <div className="fixed inset-0 z-[60] flex justify-end bg-black/25 backdrop-blur-[1px]" onMouseDown={onClose}>
      <div role="dialog" aria-modal="true" aria-label="Ask your memory" onMouseDown={(e) => e.stopPropagation()} className="slidein flex h-full w-full max-w-[560px] flex-col border-l border-line bg-white shadow-2xl">
        <header className="flex items-center gap-2.5 border-b border-line px-5 py-3">
          <span className="grid size-8 place-items-center rounded-xl bg-ink text-white"><Sparkles className="size-4" /></span>
          <div className="min-w-0 flex-1">
            <h2 className="text-[15px] font-semibold tracking-tight">Ask your memory</h2>
            <p className="truncate text-[12px] text-neutral-500">{project ? `Only ${project.name}` : `Everything in Atlas: ${plural(g.threads.length, "conversation")}`}. Answers come only from what was kept.</p>
          </div>
          <button type="button" onClick={onClose} aria-label="Close" className="grid size-8 place-items-center rounded-lg text-neutral-500 hover:bg-neutral-100 hover:text-ink"><X className="size-4" /></button>
        </header>
        <div className="scroll-thin min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-5">
          {!turns.length && (
            <div className="space-y-2 pt-6">
              <p className="text-[13px] text-neutral-500">Try</p>
              {starters.map((s) => <button key={s} type="button" onClick={() => send(s)} className="block w-full rounded-xl border border-line px-3.5 py-2.5 text-left text-[13.5px] text-ink hover:border-neutral-400">{s}</button>)}
            </div>
          )}
          {turns.map((t, n) => {
            const refs: CiteRef[] = (t.cites ?? []).map((c) => ({ n: c.n, source_id: c.thread_id, title: c.title, snippet: c.snippet }));
            const open = (c: CiteRef) => { const full = t.cites?.find((x) => x.n === c.n); if (full) onSpot({ thread: full.thread_id, at: full.at }); };
            return (
              <div key={n} className="space-y-3">
                <p className="ml-auto w-fit max-w-[85%] rounded-2xl bg-[#161616] px-3.5 py-2 text-[13.5px] text-white">{t.q}</p>
                {t.a && <div className="rich text-[14px] leading-relaxed"><RichMarkdown text={t.a} cites={refs} onCite={open} /></div>}
                {!!t.cites?.length && (
                  <div className="flex flex-wrap gap-1.5">
                    {[...new Map(t.cites.map((c) => [c.thread_id, c])).values()].map((c) => (
                      <button key={c.thread_id} type="button" onClick={() => onSpot({ thread: c.thread_id, at: c.at })} className="max-w-[240px] truncate rounded-full border border-line px-2.5 py-1 text-[11.5px] text-neutral-600 hover:border-neutral-400 hover:text-ink">{c.title}</button>
                    ))}
                  </div>
                )}
                {t.error && <p className="rounded-xl bg-orange-50 px-3 py-2 text-[13px] text-orange-800">{t.error}</p>}
              </div>
            );
          })}
          {busy && <p className="shimmer text-[13.5px]">Looking through your conversations…</p>}
          <div ref={end} />
        </div>
        <form onSubmit={(e) => { e.preventDefault(); send(q); }} className="border-t border-line p-3">
          <div className="flex items-end gap-2 rounded-2xl border border-line bg-white px-3 py-2 focus-within:border-neutral-400">
            <textarea autoFocus value={q} onChange={(e) => setQ(e.target.value)} rows={1} placeholder="What did we decide about…" aria-label="Your question"
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(q); } }} className="max-h-32 min-h-[24px] flex-1 resize-none bg-transparent text-[14px] outline-none placeholder:text-neutral-400" />
            <button type="submit" disabled={busy || !q.trim()} aria-label="Ask" className="grid size-8 shrink-0 place-items-center rounded-full bg-brand text-white hover:bg-brand-dark disabled:opacity-40"><ArrowUp className="size-4" /></button>
          </div>
        </form>
      </div>
    </div>
  );
}


/** Let a teammate read your Atlas (read-only), and take it back. Your Atlas is private to you until you add someone. */
function Sharing() {
  const toast = useToast();
  const d = useApi<{ shared_with: { id: number; name: string }[]; people: { id: number; name: string }[] }>(`${BASE}/shares`);
  const [add, setAdd] = useState<number | "">("");
  const [busy, setBusy] = useState(false);
  const act = async (fn: () => Promise<unknown>) => { setBusy(true); try { await fn(); d.reload(); } catch (e) { toast((e as Error).message, true); } finally { setBusy(false); } };
  return (
    <Card icon={Users} title="Sharing" tag="Private by default">
      <p>Your Atlas is private to you. To let a teammate read it (not change it), add them here; remove them any time. New accounts start with nothing shared.</p>
      {!!d.data?.shared_with.length && (
        <ul className="divide-y divide-line rounded-xl border border-line">
          {d.data.shared_with.map((u) => (
            <li key={u.id} className="flex items-center gap-2 px-3 py-2 text-[13px]">
              <Users className="size-3.5 text-neutral-400" /><span className="flex-1 font-medium">{u.name}</span>
              <button type="button" disabled={busy} onClick={() => act(() => api(`${BASE}/shares/${u.id}`, { method: "DELETE" }))} className="text-[12px] font-medium text-brand hover:underline">Remove</button>
            </li>
          ))}
        </ul>
      )}
      {d.data && (d.data.people.length ? (
        <div className="flex items-center gap-2">
          <select value={add} onChange={(e) => setAdd(e.target.value ? Number(e.target.value) : "")} className="h-9 flex-1 rounded-[10px] border border-line bg-white px-2.5 text-[13px] outline-none focus:border-neutral-400">
            <option value="">Add someone…</option>
            {d.data.people.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
          </select>
          <button type="button" disabled={!add || busy} onClick={() => act(async () => { await api(`${BASE}/shares`, { body: { user_id: add } }); setAdd(""); })}
            className="flex items-center gap-1.5 rounded-[10px] bg-ink px-3 py-2 text-[13px] font-medium text-white hover:bg-neutral-800 disabled:opacity-50"><UserPlus className="size-4" /> Share</button>
        </div>
      ) : !d.data.shared_with.length ? <p className="text-[12.5px] text-neutral-500">No one else uses Personal KB yet.</p> : null)}
    </Card>
  );
}
