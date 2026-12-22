"use client";
import { Sparkles } from "lucide-react";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { api, useApi } from "@/lib/api";
import { Loading, Modal, useToast } from "@/components/ui";
import { type Cite } from "../answer";
import { Composer, Starters, Thread, useAssistant, type Msg } from "../assistant";
import { PK_OFF, type Me } from "../bar";
import { chatsChanged } from "../rail";

/* The instant chat: New chat opens here with nothing to pick or fill in. The assistant can use the files and notes of
   every Personal KB project of yours and your Atlas (everything you did in Claude), and can change Atlas when you ask:
   close a task, reword a decision, rename or move a conversation, merge projects. The open chat lives in the address
   (?chat=…), so the side menu, a reload and the back button open it. */

type Chat = { id: number; title: string };
const Q = "/api/personal/quick";
const STARTERS = ["Where did I leave off?", "What is still open across my projects?", "What did I decide this week?", "Summarise my most active project"];

export default function ChatPage() {
  return <Suspense fallback={<Loading />}><InstantChat /></Suspense>;
}

function InstantChat() {
  const toast = useToast();
  const router = useRouter();
  // a citation from Atlas opens that conversation there (at the item's words); one from a file shows its passage
  const openCite = (c: Cite) => (c.atlas ? router.push(`/personal/atlas?${c.atlas.item ? `item=${c.atlas.item}` : `thread=${c.atlas.thread}`}`) : setCite(c));
  const me = useApi<Me>("/api/me");
  const [chat, setChat] = useState<Chat | null>(null);              // the chat on screen; null: a new one
  const [question, setQuestion] = useState("");
  const [cite, setCite] = useState<Cite | null>(null);
  const [opening, setOpening] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  const atBottom = useRef(true);
  const chatId = chat?.id ?? null;
  const body = useCallback(() => ({ chat_id: chatId }), [chatId]);
  const onChat = useCallback((c: Chat) => { setChat(c); chatsChanged(); }, [setChat]);
  const onError = useCallback((msg: string, q: string) => { toast(msg, true); setQuestion((cur) => cur || q); }, [toast, setQuestion]);
  const { msgs, setMsgs, busy, send, stop, patch } = useAssistant<Chat>({ url: `${Q}/chat`, body, onChat, onError });
  useEffect(() => { if (atBottom.current) end.current?.scrollIntoView({ block: "end" }); }, [msgs]);

  const want = Number(useSearchParams().get("chat") ?? 0);
  useEffect(() => {
    if (!want) {                                                    // New chat (or the address lost its chat): start empty
      if (chatId !== null) { stop(); setChat(null); setMsgs([]); }  // eslint-disable-line react-hooks/set-state-in-effect
      return;
    }
    if (want === chatId) return;
    let off = false;
    setOpening(true);
    api<Chat & { messages: Msg[] }>(`${Q}/chats/${want}`)
      .then((c) => { if (off) return; atBottom.current = true; setChat(c); setMsgs(c.messages); })
      .catch((e) => { if (!off) { toast((e as Error).message, true); window.history.replaceState(null, "", window.location.pathname); } })
      .finally(() => { if (!off) setOpening(false); });
    return () => { off = true; };
  }, [want]); // eslint-disable-line react-hooks/exhaustive-deps
  const empty = !msgs.length && !opening;
  useEffect(() => { if (empty) window.dispatchEvent(new Event("pk:compose")); }, [empty]);   // an empty chat is ready to type in
  useEffect(() => {                                                 // a chat that was just saved gets its place in the address
    if (chatId === null || chatId === want) return;
    window.history.replaceState(null, "", `${window.location.pathname}?chat=${chatId}`);
  }, [chatId]); // eslint-disable-line react-hooks/exhaustive-deps

  const ask = (text?: string, replaceFrom?: number) => {
    const q = (text ?? question).trim();
    if (!q || busy) return;
    if (text === undefined) setQuestion("");
    atBottom.current = true;
    send(q, replaceFrom);
  };

  if (me.data && !me.data.personal_kb) return <p className="p-8 text-sm text-muted">{PK_OFF}</p>;
  const composer = <Composer value={question} onChange={setQuestion} onSend={() => ask()} onStop={stop} busy={busy} placeholder="Ask anything, or tell me what to change"
    footer="Your projects and your Atlas" />;
  if (opening && !msgs.length) return <div className="h-full bg-white"><Loading /></div>;
  if (!msgs.length) {
    const first = me.data?.name?.split(" ")[0];
    return (
      <div className="flex h-full flex-col items-center justify-center bg-white px-5 pb-[12vh]">
        <div className="w-full max-w-[46rem]">
          <div className="mb-6 text-center">
            <span className="mx-auto grid size-11 place-items-center rounded-2xl bg-ink text-white"><Sparkles className="size-5" /></span>
            <h1 className="mt-4 text-[26px] font-semibold tracking-tight">{first ? `What are you working on, ${first}?` : "What are you working on?"}</h1>
            <p className="mt-1.5 text-sm text-muted">I know your Personal KB projects and everything in your Atlas, and I can update Atlas for you.</p>
          </div>
          {composer}
          <Starters items={STARTERS} onPick={(t) => ask(t)} />
        </div>
      </div>
    );
  }
  return (
    <div className="flex h-full flex-col bg-white">
      <div className="scroll-thin min-h-0 flex-1 overflow-y-auto px-5 py-6"
        onScroll={(e) => { const t = e.currentTarget; atBottom.current = t.scrollHeight - t.scrollTop - t.clientHeight < 80; }}>
        <Thread atlas msgs={msgs} busy={busy} onSend={(t, r) => ask(t, r)} onCite={openCite} onPatch={patch}
          citeExtra={(c) => <span className="text-muted"> · {c.project}</span>} />
        <div ref={end} />
      </div>
      <div className="px-5 pb-4 pt-2">{composer}</div>
      {cite && (
        <Modal title={cite.title} onClose={() => setCite(null)} width="max-w-lg">
          <p className="mb-2 text-xs text-muted">From the project {cite.project}</p>
          <p className="whitespace-pre-wrap rounded-xl bg-subtle px-3 py-2.5 text-sm leading-relaxed">{cite.snippet}</p>
        </Modal>
      )}
    </div>
  );
}
