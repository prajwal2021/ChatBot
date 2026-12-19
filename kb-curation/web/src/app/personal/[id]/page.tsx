"use client";
import { AlertTriangle, ArrowLeft, BookOpenCheck, Check, Download, ExternalLink, Eye, FileText, Globe, History, Link2, Loader2, Lock, MessageSquare, MessageSquarePlus, NotebookPen, Pencil, Plus, RefreshCw, ScanText, Search, Settings, Share2, SlidersHorizontal, Sparkles, Star, Tag, Trash2, Upload, Users, Wand2, X } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { chatsChanged } from "../rail";
import { OpenInClaude } from "../claude";
import { ShareExport, STUDIO, StudioDialog, type StudioKind } from "../studio";
import { RichMarkdown } from "@/components/chat/markdown";
import { API, api, useApi } from "@/lib/api";
import { Avatar, Badge, Button, Drawer, ErrorNote, inputCls, Label, Loading, Modal, Tabs, ToastProvider, useToast } from "@/components/ui";
import { ago, cn } from "@/lib/utils";
import { ProjectSkeleton } from "../skeleton";
import { PK_OFF, type Me } from "../bar";
import { TeamPicker, type Member, type Project } from "../team";
import { Composer, Starters, Thread, useAssistant, type Mention, type Msg } from "../assistant";
import type { Cite } from "../answer";

/* Inside one Personal KB project: its files and notes, and chats that answer from them. What shows depends on your
   role: the owner does everything, a member what their two switches allow, a visitor (public project) reads and asks. */

type Source = {
  id: number; kind: "file" | "note" | "web"; title: string; filename: string | null; size: number; status: "indexing" | "ready" | "error"; error: string | null;
  chars: number; chunks: number; embedded: boolean; updated_at: string; text?: string; cut?: boolean; added_by: string; mine: boolean;
  url: string | null; checked_at: string | null; summary: string; tags: string[]; progress: { stage?: string; done?: number; total?: number }; ocr: boolean;
};
type Sources = { sources: Source[]; ai: boolean; max_file_mb: number; types: string[]; bytes: number };
// type Cite: moved to ../answer.tsx; type Msg: ../assistant.tsx
type Chat = { id: number; title: string; updated_at: string; by: string; mine: boolean; starred?: boolean; share_token?: string | null };
type Full = Project & { team: (Member & { added_at: string })[] };

const size = (n: number) => (n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(0)} KB` : `${(n / 1048576).toFixed(1)} MB`);
const kindOf = (s: Source) => (s.kind === "note" ? "Note" : s.kind === "web" ? "Web page" : (s.filename?.split(".").pop() ?? "file").toUpperCase());
const host = (u: string | null) => { try { return u ? new URL(u).hostname.replace(/^www\./, "") : ""; } catch { return u ?? ""; } };
/** "Reading scanned pages 3 of 12" while a source is read; "Reading and indexing…" before the first step reports. */
const stageOf = (s: Source) => s.progress?.stage ? `${s.progress.stage}${s.progress.total && s.progress.total > 1 ? ` ${Math.min((s.progress.done ?? 0) + 1, s.progress.total)} of ${s.progress.total}` : "…"}` : "Reading and indexing…";
function SourceIcon({ s }: { s: Source }) {
  if (s.kind === "note") return <NotebookPen className="size-3.5 shrink-0 text-amber-600" />;
  if (s.kind === "web") return <Globe className="size-3.5 shrink-0 text-emerald-600" />;
  if (s.ocr) return <ScanText className="size-3.5 shrink-0 text-violet-600" />;
  return <FileText className="size-3.5 shrink-0 text-blue-600" />;
}
const GONE = "That project does not exist.";

export default function ProjectPage() {
  return <ToastProvider><Suspense fallback={<Loading />}><Personal /></Suspense></ToastProvider>;
}

function Personal() {
  const { id } = useParams<{ id: string }>();
  const base = `/api/personal/projects/${id}`;
  const toast = useToast();
  const project = useApi<Full>(base);
  const p = project.data;
  const list = useApi<Sources>(p ? `${base}/sources` : null);
  const chats = useApi<Chat[]>(p ? `${base}/chats` : null);
  const teamChats = useApi<Chat[]>(p?.can_see_chats ? `${base}/chats?team=1` : null);
  const me = useApi<Me>("/api/me");
  const [off, setOff] = useState<Set<number>>(new Set());          // sources left out of answers
  const [find, setFind] = useState("");
  const [open, setOpen] = useState<{ id: number; snippet?: string } | "new-note" | null>(null);
  const [chat, setChat] = useState<Chat | null>(null);              // the chat on screen; null: a new one
  const [question, setQuestion] = useState("");
  const [uploading, setUploading] = useState(0);
  const [history, setHistory] = useState(false);
  const [histTab, setHistTab] = useState<"mine" | "team">("mine");
  const [panel, setPanel] = useState<"team" | "settings" | null>(null);
  const [drag, setDrag] = useState(false);
  const [cite, setCite] = useState<Cite | null>(null);               // a cited passage open beside the chat
  const [scope, setScope] = useState<Mention[]>([]);                 // @sources for the next message only
  const file = useRef<HTMLInputElement>(null);
  const end = useRef<HTMLDivElement>(null);

  const all = useMemo(() => list.data?.sources ?? [], [list.data]);
  const reading = all.some((s) => s.status === "indexing");
  const reloadList = list.reload;
  useEffect(() => {                                              // refresh only while a source is being read
    if (!reading) return;
    const t = setInterval(reloadList, 2500);
    return () => clearInterval(t);
  }, [reading, reloadList]);

  // unsaved text in the open note: ask before it is thrown away
  const dirty = useRef(false);
  const show = (next: { id: number; snippet?: string } | "new-note" | null) => {
    if (dirty.current && !window.confirm("Discard the changes you have not saved?")) return false;
    dirty.current = false;
    setOpen(next);
    if (next) setPane("chat");                                       // on a phone, the source opens where the chat is
    return true;
  };
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => { if (dirty.current) e.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, []);

  const ready = all.filter((s) => s.status === "ready" && s.chunks > 0);
  const picked = ready.filter((s) => !off.has(s.id));
  const [tag, setTag] = useState("");                                // only sources with this tag
  const tagCounts = useMemo(() => { const m = new Map<string, number>(); for (const s of all) for (const t of s.tags ?? []) m.set(t, (m.get(t) ?? 0) + 1); return [...m].sort((a, b) => b[1] - a[1]); }, [all]);
  const shown = all.filter((s) => (!find.trim() || `${s.title} ${s.filename ?? ""} ${s.url ?? ""} ${(s.tags ?? []).join(" ")}`.toLowerCase().includes(find.trim().toLowerCase()))
    && (!tag || (s.tags ?? []).includes(tag)));
  const [linking, setLinking] = useState(false);
  const toggle = (sid: number) => setOff((o) => { const n = new Set(o); if (n.has(sid)) n.delete(sid); else n.add(sid); return n; });
  const readOnly = chat !== null && !chat.mine;

  // the chat: an assistant that searches, reads and asks back, streamed (../assistant.tsx, backend app/assistant.py)
  const chatId = chat?.id ?? null;
  const pickedKey = picked.length === ready.length ? "" : picked.map((s) => s.id).join(",");   // empty: every source
  const scopeKey = scope.map((x) => x.id).join(",");
  const body = useCallback(() => ({ chat_id: chatId, source_ids: scopeKey ? scopeKey.split(",").map(Number) : pickedKey ? pickedKey.split(",").map(Number) : [] }),
    [chatId, pickedKey, scopeKey]);
  const onChatSaved = useCallback((c: Chat) => { setChat(c); chats.reload(); teamChats.reload(); chatsChanged(); }, [chats.reload, teamChats.reload]); // eslint-disable-line react-hooks/exhaustive-deps
  const onNote = useCallback((n: { id: number; title: string }) => { toast(`Saved the note “${n.title}”.`); list.reload(); project.reload(); }, [toast, list.reload, project.reload]); // eslint-disable-line react-hooks/exhaustive-deps
  const onError = useCallback((msg: string, q: string) => { toast(msg, true); setQuestion((cur) => cur || q); }, [toast]);
  const { msgs, setMsgs, busy: asking, send, stop, patch } = useAssistant<Chat>({ url: `${base}/chat`, body, onChat: onChatSaved, onNote, onError });
  const atBottom = useRef(true);
  const scroller = useRef<HTMLDivElement>(null);
  useEffect(() => { if (atBottom.current) end.current?.scrollIntoView({ block: "end" }); }, [msgs]);

  const upload = async (files: FileList | File[]) => {
    const arr = [...files];
    setUploading(arr.length);
    let ok = 0;
    for (const f of arr) {
      try {
        const r = await fetch(`${API}${base}/sources/upload?filename=${encodeURIComponent(f.name)}`, { method: "POST", body: f, credentials: "include",
          headers: { "Content-Type": "application/octet-stream", "X-File-Type": f.type } });
        const j = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : r.status === 413 ? `${f.name} is larger than ${list.data?.max_file_mb ?? 25} MB.` : `Could not upload ${f.name} (${r.status})`);
        ok++;
      } catch (e) { toast((e as Error).message, true); }
      setUploading((n) => n - 1);
    }
    setUploading(0);
    if (ok) toast(`${ok} ${ok === 1 ? "file" : "files"} added. Reading ${ok === 1 ? "it" : "them"} now.`);
    list.reload();
    project.reload();
    if (file.current) file.current.value = "";
  };

  const loadChat = async (cid: number) => {
    if (asking) return;                                          // the answer on its way belongs to the chat that is open
    try {
      const c = await api<Chat & { messages: Msg[] }>(`${base}/chats/${cid}`);
      if (!show(null)) return;
      atBottom.current = true;
      setChat(c); setMsgs(c.messages); setHistory(false);
    } catch (e) { toast((e as Error).message, true); }
  };
  const newChat = () => { if (asking || !show(null)) return; setChat(null); setMsgs([]); setHistory(false); setCite(null); setScope([]); };
  const [renaming, setRenaming] = useState<string | null>(null);
  const [inClaude, setInClaude] = useState(false);
  const [sharing, setSharing] = useState(false);
  const [pane, setPane] = useState<"chat" | "sources">("chat");    // on a phone: which of the two panels shows
  const [studio, setStudio] = useState<StudioKind | "" | null>(null);    // open: the kind to start on ("" = default)
  const editChat = async (b: { title?: string; starred?: boolean }) => {
    if (!chat) return;
    try { const c = await api<Chat>(`${base}/chats/${chat.id}`, { method: "PATCH", body: b }); setChat((cur) => (cur ? { ...cur, ...c } : cur)); chats.reload(); chatsChanged(); }
    catch (e) { toast((e as Error).message, true); }
  };
  // the open chat lives in the address (?chat=…), so the side menu, the back button and a shared link open it;
  // ?new=1 starts a new chat and ?source=… opens a source (from ⌘K)
  const params = useSearchParams();
  const wantChat = Number(params.get("chat") ?? 0), wantNew = params.get("new"), wantSource = Number(params.get("source") ?? 0);
  useEffect(() => {
    // the address is the outside source here (side menu, ⌘K, back button): the chat on screen follows it
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (wantChat && wantChat !== chat?.id) loadChat(wantChat);
    else if (wantNew && (chat || msgs.length)) newChat();
    if (wantSource) show({ id: wantSource });
    if (wantNew || wantSource) {                                // done with them: clicking New chat again must work again
      const url = new URL(window.location.href);
      url.searchParams.delete("new"); url.searchParams.delete("source");
      window.history.replaceState(null, "", url.href);
    }
  }, [wantChat, wantNew, wantSource]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const url = new URL(window.location.href);
    url.searchParams.delete("new"); url.searchParams.delete("source");
    if (chat) url.searchParams.set("chat", String(chat.id)); else url.searchParams.delete("chat");
    if (url.href !== window.location.href) window.history.replaceState(null, "", url.href);
  }, [chat?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const dropChat = async (cid: number) => {
    if (!window.confirm("Delete this chat? This cannot be undone.")) return;
    try { await api(`${base}/chats/${cid}`, { method: "DELETE" }); if (cid === chat?.id) newChat(); chats.reload(); teamChats.reload(); chatsChanged(); } catch (e) { toast((e as Error).message, true); }
  };
  // the assistant can also answer from general knowledge and help with writing, so a project with no files can still chat
  const ask = (text?: string, replaceFrom?: number) => {
    const q = (text ?? question).trim();
    if (!q || asking || readOnly) return;
    if (ready.length && !picked.length && !scope.length) { toast("Tick at least one source to answer from.", true); return; }
    if (!show(null)) return;
    if (text === undefined) setQuestion("");
    atBottom.current = true;
    send(q, replaceFrom);
    setScope([]);                                                    // @sources were for that message only
  };
  const saveAsNote = async (m: Msg) => {
    const i = msgs.findIndex((x) => x.id === m.id);
    const asked = i > 0 ? msgs[i - 1].content : "";
    const title = (asked.split("\n")[0] || "Saved answer").slice(0, 120);
    try {
      await api(`${base}/sources/note`, { body: { title, content: m.content.replace(/\[(\d{1,3})\](?!\()/g, "") } });
      toast(`Saved as the note “${title}”.`); list.reload(); project.reload();
    } catch (e) { toast((e as Error).message, true); }
  };

  if (project.error && !p) {
    return (
      <div className="flex h-full flex-col bg-subtle">
        <div className="mx-auto mt-16 max-w-md px-6 text-center">
          {project.error === GONE ? <p className="text-sm text-muted">This project doesn&apos;t exist or you&apos;re not in it.</p>
            : project.error === PK_OFF ? <p className="text-sm text-muted">{PK_OFF} Ask an admin if you need it.</p> : <ErrorNote>{project.error}</ErrorNote>}
          {project.error !== PK_OFF && <Link href="/personal" className="mt-4 inline-flex items-center gap-1.5 text-[13px] font-medium text-ink hover:underline"><ArrowLeft className="size-3.5" /> Back to your projects</Link>}
        </div>
      </div>
    );
  }
  if (!p) return <ProjectSkeleton />;

  const visitor = p.role === "visitor";
  const people = [p.owner, ...p.team.map((m) => ({ id: m.user_id, name: m.name }))];
  const shownChats = histTab === "team" && p.can_see_chats ? teamChats.data : chats.data;
  return (
    <div className="flex h-full flex-col bg-subtle"
      onDragOver={(e) => { if (p.can_upload && e.dataTransfer.types.includes("Files")) { e.preventDefault(); setDrag(true); } }}
      onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDrag(false); }}
      onDrop={(e) => { e.preventDefault(); setDrag(false); if (p.can_upload && e.dataTransfer.files.length) upload(e.dataTransfer.files); }}>
      <div className="flex shrink-0 items-center gap-3 border-b border-line bg-white px-4 py-3 sm:px-6">
        <Link href="/personal" aria-label="Projects" className="flex shrink-0 items-center gap-1 text-[13px] text-muted hover:text-ink"><ArrowLeft className="size-3.5" /><span className="hidden sm:inline">Projects</span></Link>
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h1 className="truncate text-lg font-semibold tracking-tight">{p.name}</h1>
            {p.is_public && <Badge tone="blue">Public</Badge>}
            {p.role === "owner" ? <span className="hidden h-[22px] shrink-0 items-center rounded-full bg-brand-soft px-2 text-xs font-medium text-brand sm:inline-flex">You own</span>
              : <Badge>{visitor ? "Visitor · read-only" : "Member"}</Badge>}
          </div>
          <p className="truncate text-xs text-muted">{p.role === "owner" ? p.description : `Owner: ${p.owner.name}${p.description ? ` · ${p.description}` : ""}`}</p>
        </div>
        <div className="ml-auto flex shrink-0 items-center gap-2">
          {!visitor && (
            <button onClick={() => setPanel("team")} className="flex items-center gap-2 rounded-lg px-1.5 py-1 hover:bg-subtle" aria-label="Team">
              <span className="hidden sm:flex">{people.slice(0, 5).map((x, i) => <Avatar key={x.id} id={x.id} name={x.name} className={cn("size-6 border-2 border-white text-[10px]", i > 0 && "-ml-1.5")} />)}</span>
              <span className="inline-flex h-8 items-center gap-1.5 rounded-[10px] border border-line bg-white px-2.5 text-[13px] font-medium sm:px-3"><Users className="size-3.5" /><span className="hidden sm:inline">Team</span></span>
            </button>
          )}
          {p.role === "owner" && <Button size="sm" onClick={() => setPanel("settings")} aria-label="Project settings"><Settings className="size-3.5" /><span className="hidden sm:inline">Settings</span></Button>}
        </div>
      </div>
      {visitor && <p className="mx-4 mt-3 flex items-center gap-2 rounded-[10px] border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900"><Eye className="size-3.5 shrink-0" /> You&apos;re viewing a public KB. You can read files and ask questions; your chats are private to you.</p>}
      <input ref={file} type="file" multiple className="hidden" accept={list.data?.types.join(",")} onChange={(e) => e.target.files?.length && upload(e.target.files)} />

      {/* while a cited passage is open beside the chat, the sources list steps aside to give them room */}
      {/* a phone has room for one panel: switch between the chat and the sources */}
      <div className="mx-3 mt-3 grid grid-cols-2 rounded-xl border border-line bg-white p-1 md:hidden" role="tablist" aria-label="Show">
        {(["chat", "sources"] as const).map((v) => (
          <button key={v} role="tab" aria-selected={pane === v} onClick={() => setPane(v)}
            className={cn("rounded-lg py-1.5 text-[13px] font-medium", pane === v ? "bg-ink text-white" : "text-neutral-600")}>{v === "chat" ? "Chat" : `Sources${all.length ? ` (${all.length})` : ""}`}</button>
        ))}
      </div>
      <div className={cn("grid min-h-0 flex-1 grid-cols-1 gap-4 p-3 md:p-4", cite && !open ? "md:grid-cols-[minmax(0,1fr)]" : "md:grid-cols-[minmax(280px,340px)_minmax(0,1fr)]")}>
        {/* sources */}
        <section className={cn("min-h-0 flex-col overflow-hidden rounded-2xl border border-line bg-white", pane === "sources" ? "flex" : "hidden md:flex", cite && !open && "md:hidden")}>
          <div className="border-b border-line p-4">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold">Sources</h2>
              {p.can_upload && ready.length > 0 && <button onClick={() => setStudio("")} title="Studio: write a briefing, FAQ, study guide, timeline or comparison from these sources"
                className="ml-2 mr-auto inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[12px] font-medium text-violet-700 hover:bg-violet-50"><Wand2 className="size-3.5" /> Studio</button>}
              <span className="text-xs tabular-nums text-muted">{all.length ? `${all.length} · ${size(list.data?.bytes ?? 0)}` : ""}</span>
            </div>
            <p className="mt-1 flex items-start gap-1.5 text-xs text-muted">
              {visitor || p.is_public ? <><Globe className="mt-0.5 size-3 shrink-0" /> Public: anyone signed in can read and ask.</>
                : p.members === 1 ? <><Lock className="mt-0.5 size-3 shrink-0" /> Just you.</>
                : <><Users className="mt-0.5 size-3 shrink-0" /> Shared with the {p.members} people in this project.</>}
            </p>
            {p.team_can_ask && <p className="mt-1 flex items-start gap-1.5 text-xs text-muted"><Users className="mt-0.5 size-3 shrink-0" /> The dev team can also ask about this project in Team KB.</p>}
            {p.can_upload ? (
              <div className="mt-3 grid grid-cols-[1fr_auto_auto] gap-2">
                <Button variant="primary" busy={uploading > 0} onClick={() => file.current?.click()}><Upload className="size-4" /> Upload</Button>
                <Button onClick={() => setLinking(true)} title="Add a web page, a PDF on the web or a Google Doc"><Link2 className="size-4" /> Link</Button>
                <Button onClick={() => show("new-note")} title="Write a note"><NotebookPen className="size-4" /> Note</Button>
              </div>
            ) : !visitor && <p className="mt-3 text-xs text-muted">Only the owner and people with <b>Add files</b> can add here.</p>}
            {all.length > 5 && <div className="relative mt-3">
              <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-neutral-400" />
              <input className={cn(inputCls, "pl-9")} placeholder="Find a source" value={find} onChange={(e) => setFind(e.target.value)} />
            </div>}
            {!!tagCounts.length && (
              <div className="mt-2.5 flex flex-wrap gap-1">
                {tagCounts.slice(0, 12).map(([t, n]) => (
                  <button key={t} onClick={() => setTag((x) => (x === t ? "" : t))} aria-pressed={tag === t}
                    className={cn("inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11.5px] font-medium", tag === t ? "border-ink bg-ink text-white" : "border-line bg-white text-neutral-600 hover:border-neutral-400")}>
                    <Tag className="size-2.5" />{t}<span className={tag === t ? "text-white/70" : "text-neutral-400"}>{n}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
          {ready.length > 1 && <div className="flex items-center justify-between border-b border-line px-4 py-2 text-xs text-muted">
            <span>Answering from {picked.length} of {ready.length}</span>
            <button className="font-medium text-ink hover:underline" onClick={() => setOff(picked.length === ready.length ? new Set(ready.map((s) => s.id)) : new Set())}>{picked.length === ready.length ? "Untick all" : "Tick all"}</button>
          </div>}
          <div className="scroll-thin min-h-0 flex-1 overflow-y-auto p-2">
            {list.error && !list.data && <ErrorNote>{list.error}</ErrorNote>}
            {!list.data ? (!list.error && <Loading />) : all.length === 0 ? (
              p.can_upload ? (
                <button onClick={() => file.current?.click()} className="m-2 flex w-[calc(100%-16px)] flex-col items-center rounded-xl border border-dashed border-neutral-300 px-4 py-10 text-center hover:bg-subtle">
                  <Upload className="size-5 text-neutral-400" />
                  <span className="mt-2 text-sm font-medium">Drop files here or choose them</span>
                  <span className="mt-1 text-xs text-muted">PDF (scans too), Word, PowerPoint, Excel, HTML, text or a picture, up to {list.data.max_file_mb} MB each</span>
                </button>
              ) : <p className="px-3 py-10 text-center text-sm text-muted">No files yet.</p>
            ) : shown.map((s) => {
              const on = typeof open === "object" && open?.id === s.id;
              const usable = s.status === "ready" && s.chunks > 0;
              return (
                <div key={s.id} className={cn("group flex items-start gap-2.5 rounded-xl px-2 py-2", on ? "bg-neutral-100" : "hover:bg-subtle")}>
                  <button aria-label={off.has(s.id) ? `Answer from ${s.title}` : `Leave ${s.title} out of answers`} aria-pressed={usable && !off.has(s.id)} disabled={!usable} onClick={() => toggle(s.id)}
                    className={cn("mt-0.5 flex size-[18px] shrink-0 items-center justify-center rounded-md border", !usable ? "border-neutral-200 bg-neutral-100" : off.has(s.id) ? "border-neutral-300 bg-white" : "border-ink bg-ink text-white")}>
                    {usable && !off.has(s.id) && <Check className="size-3" strokeWidth={3} />}
                  </button>
                  <button className="min-w-0 flex-1 text-left" onClick={() => show({ id: s.id })}>
                    <span className="flex items-center gap-1.5 text-[13px] font-medium">
                      <SourceIcon s={s} />
                      <span className="truncate">{s.title}</span>
                    </span>
                    <span className="mt-0.5 flex items-center gap-1.5 text-xs text-muted">
                      {s.status === "indexing" ? <><Loader2 className="size-3 shrink-0 animate-spin" /> <span className="truncate">{stageOf(s)}</span></>
                        : s.status === "error" ? <span className="flex items-start gap-1 text-orange-700"><AlertTriangle className="mt-px size-3 shrink-0" /> {s.error}</span>
                        : <span className="truncate">{s.kind === "web" ? `${host(s.url)} · read ${ago(s.checked_at ?? s.updated_at)}` : `${kindOf(s)}${s.ocr ? " (scanned)" : ""} · ${s.kind === "file" ? size(s.size) : `${s.chars.toLocaleString()} characters`}`} · added by {s.mine ? "you" : s.added_by}{s.kind === "web" ? "" : ` · ${ago(s.updated_at)}`}</span>}
                    </span>
                    {s.status === "indexing" && !!s.progress?.total && s.progress.total > 1 && (
                      <span className="mt-1 block h-1 overflow-hidden rounded-full bg-neutral-200"><span className="block h-full rounded-full bg-ink transition-all" style={{ width: `${Math.round(100 * (s.progress.done ?? 0) / s.progress.total)}%` }} /></span>
                    )}
                    {s.status === "ready" && s.error && <span className="mt-0.5 flex items-start gap-1 text-[11.5px] text-amber-700"><AlertTriangle className="mt-px size-3 shrink-0" /> Couldn&apos;t read it again: {s.error}</span>}
                    {!!s.tags?.length && <span className="mt-1 flex flex-wrap gap-1">{s.tags.slice(0, 4).map((t) => <span key={t} className="rounded bg-neutral-100 px-1.5 py-px text-[10.5px] text-neutral-600">{t}</span>)}</span>}
                  </button>
                </div>
              );
            })}
          </div>
          {list.data && !list.data.ai && <p className="border-t border-line px-4 py-2 text-xs text-orange-800">The AI is off on this server: sources are found by keywords and answers show the matching passages.</p>}
        </section>

        {/* chat, or the source that is open */}
        <section className={cn("relative min-h-0 flex-col overflow-hidden rounded-2xl border border-line bg-white md:flex", pane === "chat" || open ? "flex" : "hidden")}>
          {open && (
            <SourceView key={open === "new-note" ? "new" : open.id} base={base} id={open === "new-note" ? null : open.id} snippet={open === "new-note" ? undefined : open.snippet}
              canEdit={(s) => p.role === "owner" || (p.can_upload && s.mine)}
              onDirty={(d) => { dirty.current = d; }}
              onClose={() => show(null)} onSaved={(s) => { dirty.current = false; list.reload(); project.reload(); setOpen({ id: s.id }); }}
              onGone={() => { dirty.current = false; setOpen(null); list.reload(); project.reload(); }} />
          )}
          {/* the chat stays mounted behind an open source, so it is where you left it when you come back */}
          <div className={cn("flex min-h-0 flex-1", open && "hidden")}>
          <div className="flex min-h-0 min-w-0 flex-1 flex-col">
              <div className="flex items-center gap-2 border-b border-line px-5 py-3">
                {renaming !== null ? (
                  <form className="min-w-0 flex-1" onSubmit={(e) => { e.preventDefault(); editChat({ title: renaming }); setRenaming(null); }}>
                    <input autoFocus value={renaming} onChange={(e) => setRenaming(e.target.value)} onBlur={() => setRenaming(null)} onKeyDown={(e) => e.key === "Escape" && setRenaming(null)}
                      aria-label="Chat name" className="w-full rounded-md border border-neutral-400 px-2 py-1 text-sm font-semibold outline-none" />
                  </form>
                ) : (
                  <h2 className="flex min-w-0 flex-1 items-center gap-1 text-sm font-semibold">
                    {chat?.mine ? <button title="Rename" onClick={() => setRenaming(chat.title)} className="truncate rounded-md px-1 py-0.5 text-left hover:bg-neutral-100">{chat.title}</button>
                      : <span className="truncate px-1">{chat ? chat.title : "New chat"}</span>}
                    {chat?.mine && <button aria-label={chat.starred ? "Unstar" : "Star"} title={chat.starred ? "Unstar" : "Star"} onClick={() => editChat({ starred: !chat.starred })}
                      className={cn("shrink-0 rounded-md p-1 hover:bg-neutral-100", chat.starred ? "text-amber-500" : "text-neutral-300 hover:text-neutral-600")}>
                      <Star className="size-3.5" fill={chat.starred ? "currentColor" : "none"} /></button>}
                  </h2>
                )}
                {chat?.mine && <Button size="sm" disabled={asking} onClick={() => setSharing(true)} title="Share or export this chat" aria-label="Share or export"><Share2 className="size-3.5" /></Button>}
                {chat?.mine && <Button size="sm" disabled={asking} onClick={() => setInClaude(true)} title="Open in Claude: carry this chat on there" aria-label="Open in Claude"><Sparkles className="size-3.5 text-[#d97757]" /><span className="hidden 2xl:inline">Open in Claude</span></Button>}
                <Button size="sm" disabled={asking} onClick={() => setHistory((h) => !h)} aria-label="Chats"><History className="size-3.5" /><span className="hidden sm:inline">Chats{chats.data?.length ? ` (${chats.data.length})` : ""}</span></Button>
                <Button size="sm" disabled={asking} onClick={newChat} aria-label="New chat"><MessageSquarePlus className="size-3.5" /><span className="hidden sm:inline">New chat</span></Button>
              </div>
              {history && (
                <div className="absolute right-4 top-14 z-20 max-h-[60%] w-80 overflow-y-auto rounded-xl border border-line bg-white p-1 shadow-lg">
                  {p.can_see_chats && (
                    <Tabs className="m-1 flex" value={histTab} onChange={setHistTab}
                      items={[{ value: "mine", label: "My chats" }, { value: "team", label: "Team chats" }]} />
                  )}
                  {histTab === "team" && p.can_see_chats && <p className="px-3 pb-1 pt-1.5 text-xs text-muted">Everyone&apos;s chats in this project. Others&apos; open read-only.</p>}
                  {!shownChats?.length ? <p className="px-3 py-4 text-center text-xs text-muted">No chats yet.</p> : shownChats.map((c) => (
                    <div key={c.id} className={cn("group flex items-center gap-1 rounded-lg px-2 py-1.5 hover:bg-neutral-100", c.id === chat?.id && "bg-neutral-100")}>
                      <button className="min-w-0 flex-1 text-left" onClick={() => loadChat(c.id)}>
                        <span className="block truncate text-[13px] font-medium">{c.title}</span>
                        <span className="block text-xs text-muted">{c.mine ? "" : `${c.by} · `}{ago(c.updated_at)}</span>
                      </button>
                      {c.mine && <button aria-label={`Delete chat ${c.title}`} onClick={() => dropChat(c.id)} className="rounded-md p-1 text-neutral-400 hover:bg-white hover:text-brand"><Trash2 className="size-3.5" /></button>}
                    </div>
                  ))}
                </div>
              )}
              <div ref={scroller} className="scroll-thin min-h-0 flex-1 overflow-y-auto px-5 py-6"
                onScroll={(e) => { const t = e.currentTarget; atBottom.current = t.scrollHeight - t.scrollTop - t.clientHeight < 80; }}>
                {msgs.length === 0 ? (
                  <ProjectHome p={p} ready={ready.length} readOnly={readOnly} chats={chats.data ?? []} onAsk={(t) => ask(t)} onOpen={(cid) => loadChat(cid)}
                    onStudio={p.can_upload && ready.length ? (k) => setStudio(k) : undefined}
                    onInstructions={p.role === "owner" ? () => setPanel("settings") : undefined} />
                ) : (
                  <>
                    <Thread msgs={msgs} busy={asking} readOnly={readOnly} onSend={(t, r) => ask(t, r)} onCite={setCite}
                      onSaveNote={p.can_upload ? saveAsNote : undefined} onPatch={patch} />
                    <div ref={end} />
                  </>
                )}
              </div>
              <div className="border-t border-line p-4">
                <div>
                  {readOnly ? (
                    <p className="flex items-center gap-2 rounded-[10px] border border-amber-200 bg-amber-50 px-3 py-2.5 text-xs text-amber-900">
                      <Eye className="size-3.5 shrink-0" /> Read-only: this is {chat?.by}&apos;s chat.
                      <button className="ml-auto font-medium underline" onClick={newChat}>Start your own</button>
                    </p>
                  ) : (
                    <Composer value={question} onChange={setQuestion} onSend={() => ask()} onStop={stop} busy={asking}
                      sources={ready.map((x) => ({ id: x.id, title: x.title }))} scope={scope} onScope={setScope}
                      placeholder={ready.length ? "Ask, or tell it what to do with these sources" : "Message the assistant"}
                      onAttach={p.can_upload ? () => file.current?.click() : undefined} attachBusy={uploading > 0}
                      footer={!ready.length ? "No source is ready yet" : picked.length === ready.length ? `Using all ${ready.length} ${ready.length === 1 ? "source" : "sources"}` : `Using ${picked.length} of ${ready.length}: ${picked.slice(0, 3).map((s) => s.title).join(", ")}${picked.length > 3 ? "…" : ""}`} />
                  )}
                </div>
              </div>
          </div>
          {cite && <CitePanel base={base} cite={cite} onClose={() => setCite(null)} onOpen={() => { setCite(null); show({ id: cite.source_id, snippet: cite.snippet }); }} />}
          </div>
        </section>
      </div>
      {drag && <div className="pointer-events-none fixed inset-0 z-50 flex items-center justify-center bg-ink/40"><p className="rounded-2xl bg-white px-8 py-6 text-base font-semibold shadow-xl">Drop to add to {p.name}</p></div>}
      {linking && <AddLink base={base} onClose={() => setLinking(false)} onAdded={() => { setLinking(false); list.reload(); project.reload(); }} />}
      {sharing && chat && <ShareExport base={base} chat={chat} onClose={() => setSharing(false)} onChanged={(t) => setChat((c) => (c ? { ...c, share_token: t } : c))} />}
      {studio !== null && <StudioDialog base={base} start={studio || undefined} sources={picked.length < ready.length ? picked.map((x) => ({ id: x.id, title: x.title })) : []}
        onClose={() => setStudio(null)} onDone={(nid) => { setStudio(null); list.reload(); project.reload(); show({ id: nid }); }} />}
      {inClaude && chat && <OpenInClaude chat={chat} project={p.name} onClose={() => { setInClaude(false); if (chat) loadChat(chat.id); }} />}
      {panel === "team" && <TeamPanel base={base} p={p} meId={me.data?.id} onClose={() => setPanel(null)} onSaved={() => { project.reload(); setPanel(null); }} />}
      {panel === "settings" && <SettingsPanel base={base} p={p} onClose={() => setPanel(null)} onSaved={() => { project.reload(); setPanel(null); }} />}
    </div>
  );
}

/* Replaced by Bar in ../bar.tsx (shared with the list page; Sign out for Personal-KB-only users):
function Bar({ name }: { name?: string }) {
  return (
    <header className="shrink-0 bg-[#161616] text-white">
      <div className="flex items-center gap-2.5 px-6 py-3.5">
        <Link href="/" className="flex items-center gap-2.5">
          <div className="flex size-7 items-center justify-center rounded-lg bg-brand"><BookOpenCheck className="size-4" /></div>
          <span className="text-[15px] font-semibold tracking-tight">KB Curation</span>
        </Link>
        <span className="ml-2 flex items-center gap-1.5 rounded-full bg-white/10 px-2.5 py-0.5 text-xs text-neutral-300"><Lock className="size-3" /> Personal KB{name ? ` · ${name}` : ""}</span>
        <Link href="/" className="ml-auto flex items-center gap-1.5 rounded-lg px-2 py-1 text-[13px] text-neutral-300 hover:bg-white/10 hover:text-white"><ArrowLeft className="size-3.5" /> All knowledge bases</Link>
      </div>
    </header>
  );
}
*/

/** Who is in the project. The owner changes it here; members see it read-only. */
function TeamPanel({ base, p, meId, onClose, onSaved }: { base: string; p: Full; meId?: number; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const owner = p.role === "owner";
  const people = useApi<{ id: number; name: string }[]>(owner ? "/api/personal/people" : null);
  const [team, setTeam] = useState<Member[]>(p.team);
  const [busy, setBusy] = useState(false);
  const changed = JSON.stringify(team.map(({ user_id, can_upload, can_see_chats }) => [user_id, can_upload, can_see_chats]))
    !== JSON.stringify(p.team.map(({ user_id, can_upload, can_see_chats }) => [user_id, can_upload, can_see_chats]));
  const save = async () => {
    setBusy(true);
    try {
      await api(`${base}/members`, { method: "PUT", body: team.map(({ user_id, can_upload, can_see_chats }) => ({ user_id, can_upload, can_see_chats })) });
      toast("Team saved.");
      onSaved();
    } catch (e) { toast((e as Error).message, true); setBusy(false); }
  };
  return (
    <Drawer title={`Team · ${p.name}`} subtitle={`${team.length + 1} ${team.length ? "people" : "person"}`} onClose={onClose}>
      <div className="flex items-center gap-2.5 border-b border-line pb-3">
        <Avatar id={p.owner.id} name={p.owner.name} className="size-7" />
        <div><p className="text-[13px] font-medium">{p.owner.name}{p.owner.id === meId && " (you)"}</p><p className="text-xs text-muted">Owner · can do everything</p></div>
      </div>
      <div className="mt-3">
        {owner ? (people.error ? <ErrorNote>{people.error}</ErrorNote> : <TeamPicker value={team} onChange={setTeam} people={people.data ?? []} />)
          : team.length ? <TeamPicker value={team} onChange={setTeam} people={[]} disabled /> : <p className="text-[13px] text-muted">No one else yet.</p>}
      </div>
      <p className="mt-3 text-xs text-muted">{owner ? "Everyone here can read the files and ask. Add files lets them add and change their own; See team chats lets them read everyone's chats." : "Only the owner can change this."}</p>
      {owner && (
        <div className="mt-5 flex justify-end gap-2">
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" busy={busy} disabled={!changed} onClick={save}>Save team</Button>
        </div>
      )}
    </Drawer>
  );
}

/** Owner only: rename, describe, public or team-only, delete. */
function SettingsPanel({ base, p, onClose, onSaved }: { base: string; p: Full; onClose: () => void; onSaved: () => void }) {
  const toast = useToast();
  const router = useRouter();
  const [name, setName] = useState(p.name);
  const [description, setDescription] = useState(p.description);
  const [instructions, setInstructions] = useState(p.instructions ?? "");
  const [isPublic, setIsPublic] = useState(p.is_public);
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try { await api(base, { method: "PATCH", body: { name, description, instructions, is_public: isPublic } }); toast("Saved."); onSaved(); }
    catch (e) { toast((e as Error).message, true); setBusy(false); }
  };
  const remove = async () => {
    if (!window.confirm(`Delete “${p.name}”?\n\nEvery file, note and chat in it is deleted, for everyone in the project. This cannot be undone.`)) return;
    setBusy(true);
    try { await api(base, { method: "DELETE" }); toast(`${p.name} deleted.`); router.push("/personal"); }
    catch (e) { toast((e as Error).message, true); setBusy(false); }
  };
  const choice = (on: boolean) => cn("rounded-xl border p-3 text-left text-xs text-muted", on ? "border-ink ring-1 ring-ink" : "border-line hover:border-neutral-300");
  return (
    <Modal title="Project settings" width="max-w-lg" onClose={onClose}
      footer={<>
        <Button variant="danger" className="mr-auto" disabled={busy} onClick={remove}><Trash2 className="size-3.5" /> Delete project</Button>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="primary" busy={busy} disabled={!name.trim()} onClick={save}>Save</Button>
      </>}>
      <Label>Name</Label>
      <input className={inputCls} value={name} onChange={(e) => setName(e.target.value)} />
      <div className="h-4" />
      <Label>Description <span className="font-normal text-muted">· optional</span></Label>
      <input className={inputCls} value={description} onChange={(e) => setDescription(e.target.value)} />
      <div className="h-4" />
      <Label>Instructions for the assistant <span className="font-normal text-muted">· optional, used in every chat here</span></Label>
      <textarea value={instructions} onChange={(e) => setInstructions(e.target.value)} rows={5} maxLength={6000}
        placeholder={"e.g. Answer as a course designer. Use short bullet points. Always mention the policy year. Say when a source is older than 2024."}
        className="w-full resize-y rounded-[10px] border border-line px-3 py-2 text-[13px] leading-relaxed outline-none placeholder:text-neutral-400 focus:border-neutral-400" />
      <p className="mt-1 text-xs text-muted">Everyone in the project gets answers that follow these. {instructions.length > 5000 && `${6000 - instructions.length} characters left.`}</p>
      <div className="h-4" />
      <Label>Who can find it</Label>
      <div className="grid grid-cols-2 gap-2" role="radiogroup" aria-label="Who can find it">
        <button type="button" role="radio" aria-checked={!isPublic} className={choice(!isPublic)} onClick={() => setIsPublic(false)}>
          <span className="mb-0.5 flex items-center gap-1.5 text-[13px] font-semibold text-ink"><Lock className="size-3.5" /> Team only</span>Just you and your team.
        </button>
        <button type="button" role="radio" aria-checked={isPublic} className={choice(isPublic)} onClick={() => setIsPublic(true)}>
          <span className="mb-0.5 flex items-center gap-1.5 text-[13px] font-semibold text-ink"><Globe className="size-3.5" /> Public</span>Anyone signed in can read and ask, in Other KBs.
        </button>
      </div>
      {p.is_public && !isPublic && <p className="mt-2 text-xs text-muted">Visitors lose access at once, and so do their chats in it.</p>}
    </Modal>
  );
}

/* Moved to ../answer.tsx (shared with Team KB):
/** The answer text with **bold**, line breaks and its [n] citations as buttons. *\/
function Answer({ text, cites, onCite }: { text: string; cites: Cite[]; onCite: (c: Cite) => void }) {
  const by = new Map(cites.map((c) => [c.n, c]));
  return (
    <div className="space-y-2">
      {text.split(/\n{2,}/).map((para, i) => (
        <p key={i} className="whitespace-pre-wrap">
          {para.split(/(\[\d+\]|\*\*[^*\n]+\*\*)/g).map((part, j) => {
            const c = /^\[(\d+)\]$/.exec(part);
            if (c) {
              const cite = by.get(Number(c[1]));
              return cite ? <button key={j} onClick={() => onCite(cite)} title={cite.title} className="mx-0.5 inline-flex size-[18px] items-center justify-center rounded-full bg-ink align-[1px] text-[10px] font-semibold text-white hover:bg-brand">{cite.n}</button> : null;
            }
            return part.startsWith("**") && part.endsWith("**") && part.length > 4 ? <strong key={j}>{part.slice(2, -2)}</strong> : <span key={j}>{part}</span>;
          })}
        </p>
      ))}
    </div>
  );
}
*/

/** What an empty chat shows: the project at a glance, its instructions, ways to start, and your chats here. */
function ProjectHome({ p, ready, readOnly, chats, onAsk, onOpen, onInstructions, onStudio }: {
  p: Full; ready: number; readOnly: boolean; chats: Chat[]; onAsk: (t: string) => void; onOpen: (cid: number) => void; onInstructions?: () => void;
  onStudio?: (k: StudioKind) => void;
}) {
  const starters = ready
    ? ["Give me an overview of what these sources cover", "What are the key dates, deadlines and numbers?", "Turn the main procedure into a step-by-step checklist", "What questions do these sources leave unanswered?"]
    : ["What kinds of files work best here?", "Help me plan what to put in this project"];
  const mine = [...chats.filter((c) => c.starred), ...chats.filter((c) => !c.starred)].slice(0, 5);
  return (
    <div className="mx-auto max-w-2xl pt-8">
      <div className="flex items-start gap-3.5">
        <div className="flex size-12 shrink-0 items-center justify-center rounded-2xl bg-ink text-white shadow-sm"><BookOpenCheck className="size-5" /></div>
        <div className="min-w-0">
          <h3 className="text-[22px] font-semibold tracking-tight">{p.name}</h3>
          <p className="mt-0.5 text-[13.5px] text-muted">
            {p.description || "A private knowledge base of your files and notes."}
            <span className="text-neutral-400"> · {ready} {ready === 1 ? "source" : "sources"} ready · {p.members} {p.members === 1 ? "person" : "people"}</span>
          </p>
        </div>
      </div>
      {p.instructions ? (
        <div className="mt-6 rounded-2xl border border-line bg-subtle/70 p-4">
          <div className="mb-1.5 flex items-center gap-1.5 text-[11.5px] font-semibold uppercase tracking-wide text-neutral-500">
            <SlidersHorizontal className="size-3.5" /> Instructions
            {onInstructions && <button onClick={onInstructions} className="ml-auto text-[12px] font-medium normal-case tracking-normal text-ink hover:underline">Edit</button>}
          </div>
          <p className="line-clamp-4 whitespace-pre-wrap text-[13.5px] leading-relaxed text-neutral-700">{p.instructions}</p>
        </div>
      ) : onInstructions && (
        <button onClick={onInstructions} className="mt-6 flex w-full items-start gap-3 rounded-2xl border border-dashed border-neutral-300 p-4 text-left hover:border-neutral-400 hover:bg-subtle/60">
          <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-white text-neutral-500 shadow-sm"><SlidersHorizontal className="size-4" /></span>
          <span>
            <span className="block text-[13.5px] font-medium">Add instructions</span>
            <span className="block text-[12.5px] text-muted">Tell the assistant how to answer in this project: the tone, the format, what to focus on. Every chat here follows them.</span>
          </span>
        </button>
      )}
      {!readOnly && <Starters onPick={onAsk} items={starters} />}
      {onStudio && (
        <div className="mt-7">
          <p className="mb-2 flex items-center gap-1.5 text-[11.5px] font-semibold uppercase tracking-wide text-neutral-500"><Wand2 className="size-3.5" /> Create from your sources</p>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
            {STUDIO.map((t) => (
              <button key={t.kind} onClick={() => onStudio(t.kind)} title={t.hint}
                className="flex flex-col items-start gap-1.5 rounded-xl border border-line bg-white p-3 text-left transition-all hover:-translate-y-px hover:border-violet-300 hover:shadow-sm">
                <t.icon className="size-4 text-violet-600" /><span className="text-[12.5px] font-medium">{t.label}</span>
              </button>
            ))}
          </div>
        </div>
      )}
      {!!mine.length && (
        <div className="mt-8">
          <p className="mb-2 text-[11.5px] font-semibold uppercase tracking-wide text-neutral-500">Your chats here</p>
          <div className="divide-y divide-line overflow-hidden rounded-xl border border-line bg-white">
            {mine.map((c) => (
              <button key={c.id} onClick={() => onOpen(c.id)} className="flex w-full items-center gap-2.5 px-3.5 py-2.5 text-left hover:bg-subtle">
                {c.starred ? <Star className="size-3.5 shrink-0 text-amber-500" fill="currentColor" /> : <MessageSquare className="size-3.5 shrink-0 text-neutral-400" />}
                <span className="min-w-0 flex-1 truncate text-[13.5px]">{c.title}</span>
                <span className="shrink-0 text-xs text-muted">{ago(c.updated_at)}</span>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

/** A cited passage beside the chat, as Claude opens citations: the source with the passage highlighted and scrolled
 *  to, without leaving the conversation. */
function CitePanel({ base, cite, onClose, onOpen }: { base: string; cite: Cite; onClose: () => void; onOpen: () => void }) {
  const q = useApi<Source>(`${base}/sources/${cite.source_id}`);
  const s = q.data;
  const mark = useRef<HTMLElement>(null);
  useEffect(() => { mark.current?.scrollIntoView({ block: "center", behavior: "smooth" }); }, [s?.id, cite.snippet]);
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);
  const body = s?.text ?? "";
  const at = body ? body.indexOf(cite.snippet.slice(0, 160)) : -1;
  return (
    <aside aria-label={`Source ${cite.n}: ${cite.title}`} className="slidein flex w-[min(440px,48%)] shrink-0 flex-col border-l border-line bg-white max-md:absolute max-md:inset-0 max-md:z-20 max-md:w-full max-md:border-l-0">
      <div className="flex items-start gap-2.5 border-b border-line px-4 py-3">
        <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-blue-50 text-blue-600"><FileText className="size-4" /></span>
        <div className="min-w-0 flex-1">
          <p className="flex items-center gap-1.5 text-[13.5px] font-semibold"><span className="grid h-[18px] min-w-[18px] place-items-center rounded-md bg-ink px-1 text-[10.5px] text-white">{cite.n}</span><span className="truncate">{cite.title}</span></p>
          <p className="mt-0.5 truncate text-xs text-muted">{s ? `${kindOf(s)} · added by ${s.mine ? "you" : s.added_by} · ${ago(s.updated_at)}` : cite.by ? `added by ${cite.by}` : "\u00a0"}</p>
        </div>
        <button onClick={onClose} aria-label="Close source" className="rounded-lg p-1.5 text-neutral-400 hover:bg-neutral-100 hover:text-ink"><X className="size-4" /></button>
      </div>
      <div className="border-b border-line bg-amber-50/60 px-4 py-3">
        <p className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-amber-800">Cited passage</p>
        <p className="line-clamp-6 text-[13px] leading-relaxed text-neutral-800">{cite.snippet}</p>
      </div>
      <div className="scroll-thin min-h-0 flex-1 overflow-y-auto px-5 py-4">
        {q.error && !s ? <ErrorNote>{q.error}</ErrorNote> : !s ? <Loading /> : !body ? <p className="text-sm text-muted">Nothing to show.</p> : (
          <pre className="whitespace-pre-wrap break-words font-sans text-[13px] leading-relaxed text-neutral-600">
            {at >= 0 ? <>{body.slice(0, at)}<mark ref={mark} className="rounded bg-yellow-200 px-0.5 text-ink">{body.slice(at, at + cite.snippet.length)}</mark>{body.slice(at + cite.snippet.length)}</> : body}
          </pre>
        )}
      </div>
      <div className="flex items-center gap-2 border-t border-line px-4 py-2.5">
        <Button size="sm" onClick={onOpen}><FileText className="size-3.5" /> Open full source</Button>
        {s?.kind === "file" && <a href={`${API}${base}/sources/${s.id}/file`}><Button size="sm"><Download className="size-3.5" /> Original</Button></a>}
      </div>
    </aside>
  );
}

/** "Add a link": a web page, a PDF on the web, or a Google Doc shared by link. Read now, and every day after. */
function AddLink({ base, onClose, onAdded }: { base: string; onClose: () => void; onAdded: () => void }) {
  const toast = useToast();
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const add = async () => {
    setBusy(true);
    setErr("");
    try { await api(`${base}/sources/link`, { body: { url } }); toast("Added. Reading the page…"); onAdded(); }
    catch (e) { setErr((e as Error).message); setBusy(false); }
  };
  return (
    <Modal title="Add a link" width="max-w-lg" onClose={onClose}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} disabled={!url.trim()} onClick={add}>Add link</Button></>}>
      <Label>Web address</Label>
      <input autoFocus className={inputCls} value={url} onChange={(e) => { setUrl(e.target.value); setErr(""); }} onKeyDown={(e) => e.key === "Enter" && url.trim() && add()}
        placeholder="https://www.depts.ttu.edu/… or a Google Docs link" />
      <ul className="mt-3 space-y-1.5 text-[12.5px] text-muted">
        <li className="flex gap-2"><Globe className="mt-0.5 size-3.5 shrink-0 text-emerald-600" /> A web page: its main text is read (menus and footers left out).</li>
        <li className="flex gap-2"><FileText className="mt-0.5 size-3.5 shrink-0 text-blue-600" /> A PDF on the web, scanned ones too.</li>
        <li className="flex gap-2"><BookOpenCheck className="mt-0.5 size-3.5 shrink-0 text-neutral-500" /> A Google Doc, Sheet or Slides shared as “Anyone with the link”.</li>
        <li className="flex gap-2"><RefreshCw className="mt-0.5 size-3.5 shrink-0 text-neutral-500" /> It&apos;s read again every day, so answers follow the page when it changes.</li>
      </ul>
      {err && <p className="mt-3 rounded-lg bg-orange-50 px-3 py-2 text-[13px] text-orange-800">{err}</p>}
    </Modal>
  );
}

/** Above a source's text: its summary, where it came from (and reading it again), how it was read, and its tags. */
function SourceFacts({ s, base, canEdit, onChanged }: { s: Source; base: string; canEdit: boolean; onChanged: (s: Source) => void }) {
  const toast = useToast();
  const [adding, setAdding] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const saveTags = async (tags: string[]) => {
    try { onChanged(await api<Source>(`${base}/sources/${s.id}`, { method: "PUT", body: { tags } })); } catch (e) { toast((e as Error).message, true); }
  };
  const refresh = async () => {
    setBusy(true);
    try { onChanged(await api<Source>(`${base}/sources/${s.id}/refresh`, { body: {} })); toast("Reading the page again…"); }
    catch (e) { toast((e as Error).message, true); } finally { setBusy(false); }
  };
  if (!s.summary && !s.url && !s.ocr && !s.tags?.length && !canEdit) return null;
  return (
    <div className="space-y-2.5 border-b border-line px-5 py-3">
      {s.summary && (
        <div className="rounded-xl bg-subtle px-3.5 py-2.5">
          <p className="mb-0.5 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-neutral-500"><Sparkles className="size-3" /> Summary</p>
          <p className="text-[13px] leading-relaxed text-neutral-700">{s.summary}</p>
        </div>
      )}
      {s.url && (
        <div className="flex flex-wrap items-center gap-2 text-[12.5px]">
          <a href={s.url} target="_blank" rel="noreferrer noopener" className="flex min-w-0 items-center gap-1 font-medium text-emerald-700 hover:underline"><ExternalLink className="size-3.5 shrink-0" /><span className="truncate">{s.url}</span></a>
          <span className="text-muted">· read {ago(s.checked_at ?? s.updated_at)}, again every day</span>
          {canEdit && <Button size="sm" busy={busy} disabled={s.status === "indexing"} onClick={refresh}><RefreshCw className="size-3" /> Read again now</Button>}
        </div>
      )}
      {s.status === "ready" && s.error && <p className="flex items-start gap-1.5 rounded-lg bg-amber-50 px-3 py-2 text-[12.5px] text-amber-900"><AlertTriangle className="mt-0.5 size-3.5 shrink-0" /> The last read failed, so this is the copy from before: {s.error}</p>}
      {s.ocr && <p className="flex items-start gap-1.5 text-[12.5px] text-violet-800"><ScanText className="mt-0.5 size-3.5 shrink-0" /> Read from pictures of the pages. Check names and numbers against the original.</p>}
      {(canEdit || !!s.tags?.length) && (
        <div className="flex flex-wrap items-center gap-1.5">
          {(s.tags ?? []).map((t) => (
            <span key={t} className="inline-flex items-center gap-1 rounded-full bg-neutral-100 py-0.5 pl-2 pr-1 text-[12px] text-neutral-700">
              <Tag className="size-2.5" />{t}
              {canEdit && <button aria-label={`Remove tag ${t}`} onClick={() => saveTags(s.tags.filter((x) => x !== t))} className="rounded-full p-0.5 hover:bg-neutral-200"><X className="size-2.5" /></button>}
            </span>
          ))}
          {canEdit && (adding === null ? (
            <button onClick={() => setAdding("")} className="inline-flex items-center gap-1 rounded-full border border-dashed border-neutral-300 px-2 py-0.5 text-[12px] text-neutral-500 hover:border-neutral-400 hover:text-ink"><Plus className="size-3" /> Tag</button>
          ) : (
            <form onSubmit={(e) => { e.preventDefault(); if (adding.trim()) saveTags([...(s.tags ?? []), adding.trim()]); setAdding(null); }}>
              <input autoFocus value={adding} onChange={(e) => setAdding(e.target.value)} onBlur={() => setAdding(null)} onKeyDown={(e) => e.key === "Escape" && setAdding(null)}
                placeholder="e.g. policy" maxLength={40} aria-label="New tag" className="h-6 w-28 rounded-full border border-neutral-400 px-2 text-[12px] outline-none" />
            </form>
          ))}
        </div>
      )}
    </div>
  );
}

function SourceView({ base, id, snippet, canEdit, onClose, onSaved, onGone, onDirty }: { base: string; id: number | null; snippet?: string; canEdit: (s: Source) => boolean; onClose: () => void; onSaved: (s: Source) => void; onGone: () => void; onDirty: (dirty: boolean) => void }) {
  const toast = useToast();
  const q = useApi<Source>(id ? `${base}/sources/${id}` : null);
  const s = q.data;
  const reloadSource = q.reload;
  const reading = s?.status === "indexing";
  useEffect(() => {                                              // refresh only while it is being read
    if (!reading) return;
    const t = setInterval(reloadSource, 2500);
    return () => clearInterval(t);
  }, [reading, reloadSource]);
  const note = id === null || s?.kind === "note";
  const mayEdit = id === null || (!!s && canEdit(s));             // a new note: only offered to people who can add
  const [title, setTitle] = useState<string | null>(null);
  const [content, setContent] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(id === null);
  const mark = useRef<HTMLElement>(null);
  useEffect(() => { mark.current?.scrollIntoView({ block: "center" }); }, [s?.id, snippet]);

  const t = title ?? s?.title ?? "";
  const body = content ?? s?.text ?? "";
  const dirty = id === null ? !!(t.trim() || body.trim()) : (title !== null && title.trim() !== s?.title) || (content !== null && content !== s?.text);
  useEffect(() => { onDirty(dirty); return () => onDirty(false); }, [dirty, onDirty]);
  const save = async () => {
    setBusy(true);
    try {
      const r = id === null ? await api<Source>(`${base}/sources/note`, { body: { title: t, content: body } })
        : await api<Source>(`${base}/sources/${id}`, { method: "PUT", body: { title: t, ...(note && content !== null ? { content: body } : {}) } });
      toast(id === null ? "Note added" : "Saved");
      setTitle(null); setContent(null); setEditing(false);
      if (id !== null) q.setData(r);                              // show what was saved at once, not the copy from before
      onSaved(r);
    } catch (e) { toast((e as Error).message, true); } finally { setBusy(false); }
  };
  const remove = async () => {
    if (!s || !window.confirm(`Delete “${s.title}” from this project? This cannot be undone.`)) return;
    try { await api(`${base}/sources/${s.id}`, { method: "DELETE" }); toast("Deleted"); onGone(); } catch (e) { toast((e as Error).message, true); }
  };
  const again = async () => { if (!s) return; try { await api(`${base}/sources/${s.id}/reindex`, { body: {} }); q.reload(); onSaved(s); } catch (e) { toast((e as Error).message, true); } };

  const at = snippet && s?.text ? s.text.indexOf(snippet.slice(0, 160)) : -1;
  if (id !== null && q.error && !s) return <div className="p-5"><ErrorNote>{q.error}</ErrorNote></div>;
  if (id !== null && !s) return <Loading />;
  return (
    <>
      <div className="flex items-center gap-2 border-b border-line px-5 py-3">
        <button onClick={onClose} aria-label="Back to the chat" className="flex items-center gap-1.5 rounded-lg px-2 py-1 text-[13px] font-medium text-neutral-600 hover:bg-neutral-100"><ArrowLeft className="size-3.5" /> Chat</button>
        <input value={t} onChange={(e) => setTitle(e.target.value)} readOnly={!mayEdit} placeholder={id === null ? "Note title" : "Title"} aria-label="Title"
          className={cn("min-w-0 flex-1 rounded-lg border border-transparent bg-transparent px-2 py-1 text-sm font-semibold outline-none", mayEdit && "hover:border-line focus:border-neutral-400")} />
        {mayEdit && note && id !== null && !editing && <Button size="sm" onClick={() => setEditing(true)}><Pencil className="size-3.5" /> Edit</Button>}
        {s?.kind === "file" && <a href={`${API}${base}/sources/${s.id}/file`}><Button size="sm"><Download className="size-3.5" /> Original</Button></a>}
        {mayEdit && s?.status === "error" && s.kind === "file" && <Button size="sm" onClick={again}><RefreshCw className="size-3.5" /> Try again</Button>}
        {mayEdit && dirty && <Button size="sm" variant="primary" busy={busy} onClick={save}>{id === null ? "Add note" : "Save"}</Button>}
        {mayEdit && s && <Button size="sm" onClick={remove} aria-label="Delete"><Trash2 className="size-3.5" /></Button>}
        {id === null && <Button size="sm" onClick={onClose} aria-label="Cancel"><X className="size-3.5" /></Button>}
      </div>
      {s && <p className="border-b border-line bg-subtle px-5 py-1.5 text-xs text-muted">
        {s.status === "indexing" ? stageOf(s) : s.status === "error" ? <span className="text-orange-700">{s.error}</span>
          : <>{kindOf(s)} · added by {s.mine ? "you" : s.added_by} · {s.chars.toLocaleString()} characters in {s.chunks} {s.chunks === 1 ? "passage" : "passages"} · {s.embedded ? "found by meaning and keywords" : "found by keywords"} · updated {ago(s.updated_at)}</>}
      </p>}
      {s && !(note && editing) && <SourceFacts s={s} base={base} canEdit={mayEdit} onChanged={(n) => { q.setData(n); onSaved(n); }} />}
      {note && editing && mayEdit ? (
        <textarea autoFocus={id === null} value={body} onChange={(e) => setContent(e.target.value)} placeholder="Write anything you want to ask about later: notes, procedures, contacts, meeting minutes…"
          className="min-h-0 flex-1 resize-none px-6 py-5 text-sm leading-relaxed outline-none placeholder:text-neutral-400" />
      ) : (
        <div className="scroll-thin min-h-0 flex-1 overflow-y-auto px-6 py-5">
          {!body ? <p className="text-sm text-muted">{s?.status === "indexing" ? "The text shows here once the file is read." : "Nothing to show."}</p> : (
            note && at < 0 ? <RichMarkdown text={body} /> : (      // a note reads as a document; a highlighted passage stays plain
            <pre className="whitespace-pre-wrap break-words font-sans text-sm leading-relaxed">
              {at >= 0 ? <>{body.slice(0, at)}<mark ref={mark} className="rounded bg-yellow-200 px-0.5">{body.slice(at, at + snippet!.length)}</mark>{body.slice(at + snippet!.length)}</> : body}
            </pre>)
          )}
          {s?.cut && <p className="mt-4 text-xs text-muted">Only the first part is shown here. The whole file is indexed.</p>}
        </div>
      )}
    </>
  );
}
