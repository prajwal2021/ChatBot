"use client";
import { Check, CheckCircle2, ChevronDown, Copy, ExternalLink, Monitor, Plug, Terminal } from "lucide-react";
import { useState, type ReactNode } from "react";
import { useApi } from "@/lib/api";
import { ago, cn } from "@/lib/utils";
import { Modal } from "@/components/ui";

/* "Open in Claude": carry a Personal KB chat on in claude.ai, Claude Desktop or Claude Code. Claude reaches Personal KB
   through the KB Curation connector (backend pk_tools.py): it loads the chat with its cited passages, answers from the
   same sources, and saves the new turns back here, where they show as "From Claude". */

type Connect = { mcp_url: string; tokens: { id: number; name: string; kind: string; last_used_at: string | null }[] };

export function claudePrompt(chat: { id: number; title: string }, project: string) {
  return `Continue my Personal KB chat “${chat.title}” (chat ${chat.id}, project ${project}) using the KB Curation connector: `
    + `open it with pk_open_chat and pick up where we left off. Answer from that project's sources and cite them. `
    + `When I say I'm done, save the new turns back to the chat with pk_save_to_chat.`;
}

function CopyBox({ text, mono }: { text: string; mono?: boolean }) {
  const [done, setDone] = useState(false);
  return (
    <div className="flex items-start gap-2 rounded-xl border border-line bg-subtle p-2.5">
      <p className={cn("min-w-0 flex-1 whitespace-pre-wrap break-words text-[12.5px] leading-relaxed text-neutral-700", mono && "font-mono text-[12px]")}>{text}</p>
      <button type="button" onClick={async () => { await navigator.clipboard.writeText(text); setDone(true); setTimeout(() => setDone(false), 1500); }}
        className="flex shrink-0 items-center gap-1 rounded-md border border-line bg-white px-2 py-1 text-[11.5px] font-medium hover:bg-neutral-50">
        {done ? <><Check className="size-3" /> Copied</> : <><Copy className="size-3" /> Copy</>}
      </button>
    </div>
  );
}

function Fold({ icon, title, open: start = false, children }: { icon: ReactNode; title: string; open?: boolean; children: ReactNode }) {
  const [open, setOpen] = useState(start);
  return (
    <div className="rounded-xl border border-line">
      <button type="button" onClick={() => setOpen((o) => !o)} className="flex w-full items-center gap-2 px-3.5 py-2.5 text-left text-[13px] font-medium">
        {icon}<span className="flex-1">{title}</span><ChevronDown className={cn("size-3.5 text-neutral-400 transition-transform", open && "rotate-180")} />
      </button>
      {open && <div className="space-y-2.5 border-t border-line px-3.5 py-3 text-[12.5px] text-neutral-700">{children}</div>}
    </div>
  );
}

/** The dialog behind "Open in Claude" on a chat. */
export function OpenInClaude({ chat, project, onClose }: { chat: { id: number; title: string }; project: string; onClose: () => void }) {
  const c = useApi<Connect>("/api/orbit/connect");
  const prompt = claudePrompt(chat, project);
  const linked = (c.data?.tokens ?? []).filter((t) => t.kind === "access");
  const used = linked.map((t) => t.last_used_at).filter(Boolean).sort().at(-1);
  return (
    <Modal title="Continue in Claude" width="max-w-lg" onClose={onClose}>
      <p className="text-[13.5px] text-neutral-700">Claude opens <b>“{chat.title}”</b> with everything said so far and the passages it cited, answers from the same sources, and saves what you add back here.</p>
      <div className={cn("mt-4 flex items-center gap-2 rounded-xl px-3 py-2 text-[12.5px]", linked.length ? "bg-emerald-50 text-emerald-800" : "bg-amber-50 text-amber-900")}>
        {linked.length ? <><CheckCircle2 className="size-4 shrink-0" /> Claude is connected to your account{used ? ` · last used ${ago(used)}` : ""}.</>
          : <><Plug className="size-4 shrink-0" /> First connect Claude to KB Curation once (below), then come back here.</>}
      </div>
      <a href={`https://claude.ai/new?q=${encodeURIComponent(prompt)}`} target="_blank" rel="noreferrer noopener"
        className="mt-4 flex h-10 items-center justify-center gap-2 rounded-xl bg-[#d97757] text-[14px] font-medium text-white shadow-sm hover:bg-[#c4684a]">
        <ExternalLink className="size-4" /> Open in claude.ai
      </a>
      <p className="mt-1.5 text-center text-[11.5px] text-muted">Opens a new chat in Claude with this message ready to send.</p>
      <div className="mt-4 space-y-2">
        <p className="text-[11.5px] font-semibold uppercase tracking-wide text-neutral-500">Or paste this into Claude yourself</p>
        <CopyBox text={prompt} />
      </div>
      <div className="mt-4 space-y-2">
        <Fold icon={<Monitor className="size-4 text-neutral-500" />} title="Connect claude.ai or Claude Desktop (once)" open={!linked.length}>
          <ol className="list-decimal space-y-1.5 pl-4">
            <li>In Claude, open <b>Settings → Connectors</b> and choose <b>Add custom connector</b>.</li>
            <li>Name it <b>KB Curation</b> and paste this address:</li>
          </ol>
          {c.data ? <CopyBox text={c.data.mcp_url} mono /> : <p className="text-muted">Loading…</p>}
          <ol start={3} className="list-decimal space-y-1.5 pl-4">
            <li>Choose <b>Connect</b> and sign in with your KB Curation account, then <b>Allow</b>.</li>
            <li>In a chat, make sure the KB Curation connector is turned on (the tools menu).</li>
          </ol>
          <p className="text-muted">If your organization manages Claude, an owner may need to allow custom connectors first.</p>
        </Fold>
        <Fold icon={<Terminal className="size-4 text-neutral-500" />} title="Claude Code">
          <p>Add the connector once (you&apos;ll sign in in the browser):</p>
          {c.data && <CopyBox mono text={`claude mcp add --scope user --transport http kb-curation ${c.data.mcp_url}`} />}
          <p>Then start Claude Code and paste the message above, or run:</p>
          <CopyBox mono text={`claude "${prompt.replace(/"/g, '\\"')}"`} />
        </Fold>
      </div>
    </Modal>
  );
}
