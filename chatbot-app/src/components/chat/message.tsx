"use client";

import { memo, useState } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { AlertCircle, Check, Copy, LifeBuoy, RotateCcw, ThumbsDown, ThumbsUp } from "lucide-react";
import { cn } from "@/lib/utils";
import { Message } from "@/types/chat";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { BrandMark } from "@/components/chat/brand-mark";
import { API_URL } from "@/lib/api";

interface MessageBubbleProps {
  message: Message;
  isLast?: boolean;
  onRegenerate?: () => void;
  onFeedback?: (messageId: string, value: "up" | "down" | null, text?: string) => void;
  /** Sends the question behind this answer to the team. Absent when that isn't set up. */
  onHandoff?: (messageId: string, form: { name: string; email: string; note: string }) => Promise<void>;
}

const markdownComponents: Components = {
  a: ({ href, children }) => (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  ),
  table: ({ children }) => (
    <div className="table-wrap">
      <table>{children}</table>
    </div>
  ),
};

const Markdown = memo(function Markdown({ content }: { content: string }) {
  return (
    <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
      {content}
    </ReactMarkdown>
  );
});

export function MessageBubble({ message, isLast, onRegenerate, onFeedback, onHandoff }: MessageBubbleProps) {
  const isUser = message.role === "user";
  const [copied, setCopied] = useState(false);
  const [panel, setPanel] = useState<"why" | "team" | null>(null);
  const [why, setWhy] = useState("");
  const [whySent, setWhySent] = useState(false);
  const liked = message.feedback ?? null;
  const canRate = Boolean(message.logId && onFeedback);
  const rate = (value: "up" | "down") => {
    const next = liked === value ? null : value;
    onFeedback?.(message.id, next);
    setWhySent(false);
    setPanel(next === "down" ? "why" : null);
  };
  const sendWhy = () => {
    if (!why.trim()) return;
    onFeedback?.(message.id, "down", why);
    setWhySent(true);
  };

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(message.content);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      /* clipboard unavailable (e.g. insecure context) */
    }
  };

  const time = new Date(message.timestamp).toLocaleTimeString([], {
    hour: "numeric",
    minute: "2-digit",
  });

  if (isUser) {
    return (
      <div
        id={`msg-${message.id}`}
        data-user-message={message.id}
        className="group flex scroll-mt-6 flex-col items-end px-4 py-3 animate-in fade-in slide-in-from-bottom-1 duration-300 sm:px-6"
      >
        <div className="max-w-[85%] whitespace-pre-wrap break-words rounded-3xl bg-secondary px-4 py-2.5 text-[0.9375rem] leading-relaxed text-secondary-foreground sm:max-w-[75%]">
          {message.content}
        </div>
        <div className="mt-1 flex items-center gap-0.5 pr-1 opacity-0 transition-opacity group-hover:opacity-100 focus-within:opacity-100">
          <span className="mr-1 text-[11px] text-muted-foreground">{time}</span>
          <ActionButton label={copied ? "Copied" : "Copy"} onClick={handleCopy}>
            {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
          </ActionButton>
        </div>
      </div>
    );
  }

  const thinking = message.isStreaming && !message.content;

  return (
    <div className="group flex gap-3 px-4 py-3 animate-in fade-in duration-300 sm:gap-4 sm:px-6">
      <BrandMark size="sm" className="mt-0.5" />

      <div className="min-w-0 flex-1 pt-0.5">
        {thinking ? (
          <div className="flex h-7 items-center gap-1.5 text-sm text-muted-foreground" aria-live="polite">
            <span>Thinking</span>
            <span className="flex gap-1">
              <span className="thinking-dot h-1 w-1 rounded-full bg-current" />
              <span className="thinking-dot h-1 w-1 rounded-full bg-current [animation-delay:150ms]" />
              <span className="thinking-dot h-1 w-1 rounded-full bg-current [animation-delay:300ms]" />
            </span>
          </div>
        ) : message.error ? (
          <div className="flex items-start gap-2.5 rounded-xl border border-destructive/25 bg-destructive/5 px-4 py-3 text-sm text-foreground">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-destructive" />
            <span>{message.content}</span>
          </div>
        ) : (
          <div className="chat-prose">
            <Markdown content={message.content} />
          </div>
        )}

        {/* Inline images (assistant only) */}
        {!message.isStreaming && message.imageIds && message.imageIds.length > 0 && (
          <div className="mt-3 flex flex-wrap gap-2">
            {message.imageIds.map((id) => (
              <img
                key={id}
                src={`${API_URL}/static/images/${id}`}
                alt="Knowledge base illustration"
                className="max-w-xs rounded-xl border border-border object-contain shadow-sm"
                onError={(e) => {
                  (e.target as HTMLImageElement).style.display = "none";
                }}
              />
            ))}
          </div>
        )}

        {!message.isStreaming && (
          <div
            className={cn(
              "-ml-1.5 mt-2 flex items-center gap-0.5 transition-opacity",
              isLast ? "opacity-100" : "opacity-0 group-hover:opacity-100 focus-within:opacity-100"
            )}
          >
            {!message.error && (
              <>
                <ActionButton label={copied ? "Copied" : "Copy"} onClick={handleCopy}>
                  {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                </ActionButton>
                {canRate && (
                  <>
                    <ActionButton label="Good response" onClick={() => rate("up")} active={liked === "up"}>
                      <ThumbsUp className={cn("h-3.5 w-3.5", liked === "up" && "fill-current")} />
                    </ActionButton>
                    <ActionButton label="Bad response" onClick={() => rate("down")} active={liked === "down"}>
                      <ThumbsDown className={cn("h-3.5 w-3.5", liked === "down" && "fill-current")} />
                    </ActionButton>
                  </>
                )}
              </>
            )}
            {onRegenerate && (
              <ActionButton label={message.error ? "Try again" : "Regenerate"} onClick={onRegenerate}>
                <RotateCcw className="h-3.5 w-3.5" />
              </ActionButton>
            )}
            {onHandoff && !message.error && !message.handoff && (
              <ActionButton label="Send this to the team" onClick={() => setPanel(panel === "team" ? null : "team")} active={panel === "team"}>
                <LifeBuoy className="h-3.5 w-3.5" />
              </ActionButton>
            )}
            <span className="ml-1.5 text-[11px] text-muted-foreground">{time}</span>
          </div>
        )}

        {!message.isStreaming && panel === "why" && liked === "down" && (
          <div className="mt-2 max-w-md rounded-xl border border-border bg-background p-3 text-sm">
            {whySent ? (
              <p className="text-muted-foreground">Thanks, that helps us fix it.</p>
            ) : (
              <>
                <label htmlFor={`why-${message.id}`} className="mb-1.5 block text-[13px] font-medium">What was wrong? (optional)</label>
                <textarea
                  id={`why-${message.id}`}
                  value={why}
                  onChange={(e) => setWhy(e.target.value)}
                  rows={2}
                  maxLength={2000}
                  placeholder="It didn't answer my question, it was out of date…"
                  className="w-full resize-none rounded-lg border border-border bg-background px-2.5 py-1.5 text-sm outline-none focus:border-foreground/40"
                />
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <button type="button" onClick={sendWhy} disabled={!why.trim()} className="rounded-lg bg-primary px-3 py-1.5 text-[13px] font-medium text-primary-foreground disabled:opacity-50">Send</button>
                  {onHandoff && !message.handoff && (
                    <button type="button" onClick={() => setPanel("team")} className="rounded-lg border border-border px-3 py-1.5 text-[13px] hover:bg-secondary">Send my question to the team</button>
                  )}
                  <button type="button" onClick={() => setPanel(null)} className="px-1 text-[13px] text-muted-foreground hover:text-foreground">Close</button>
                </div>
              </>
            )}
          </div>
        )}

        {!message.isStreaming && message.offerPerson && onHandoff && !message.handoff && !message.error && panel !== "team" && (
          <div className="mt-2 flex max-w-md flex-wrap items-center gap-2 rounded-xl border border-border bg-secondary/40 px-3 py-2 text-[13px]">
            <span className="text-muted-foreground">Need more help with this?</span>
            <button type="button" onClick={() => setPanel("team")} className="inline-flex items-center gap-1.5 rounded-lg bg-primary px-2.5 py-1 font-medium text-primary-foreground">
              <LifeBuoy className="h-3.5 w-3.5" /> Talk to a person
            </button>
          </div>
        )}

        {!message.isStreaming && panel === "team" && onHandoff && !message.handoff && (
          <HandoffForm note={why} onCancel={() => setPanel(null)} onSend={(form) => onHandoff(message.id, form)} />
        )}

        {message.handoff && (
          <div className="mt-2 max-w-md rounded-xl border border-border bg-background p-3 text-sm" role="status">
            Your question was sent to the team. Reference <span className="font-medium">{message.handoff.ref}</span>.{" "}
            {message.handoff.url ? (
              <>
                <a href={message.handoff.url} target="_blank" rel="noopener noreferrer" className="underline">Follow it and see the reply here</a>
                <span className="text-muted-foreground"> (keep this link: it&apos;s how you&apos;ll see the answer).</span>
              </>
            ) : (
              <span className="text-muted-foreground">Keep this reference if you contact the team again.</span>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function HandoffForm({
  note,
  onCancel,
  onSend,
}: {
  note: string;
  onCancel: () => void;
  onSend: (form: { name: string; email: string; note: string }) => Promise<void>;
}) {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [more, setMore] = useState(note);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const field = "w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-sm outline-none focus:border-foreground/40";
  const send = async () => {
    setBusy(true);
    setError("");
    try {
      await onSend({ name, email, note: more });
    } catch (e) {
      setError(e instanceof Error ? e.message : "That couldn't be sent. Please try again.");
      setBusy(false);
    }
  };
  return (
    <form
      className="mt-2 max-w-md space-y-2 rounded-xl border border-border bg-background p-3 text-sm"
      onSubmit={(e) => { e.preventDefault(); void send(); }}
    >
      <p className="text-[13px] font-medium">Send this to the team</p>
      <p className="text-[13px] text-muted-foreground">
        A TTU staff member will read your question and this conversation to help you. Please don&apos;t include your student ID,
        Social Security number, passwords or health details. You&apos;ll get a private link to see their reply.
      </p>
      <input className={field} value={name} onChange={(e) => setName(e.target.value)} placeholder="Your name (optional)" maxLength={80} aria-label="Your name" />
      <input className={field} type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="Email, if the team may contact you (optional)" maxLength={160} aria-label="Email" />
      <textarea className={cn(field, "resize-none")} rows={2} value={more} onChange={(e) => setMore(e.target.value)} placeholder="Anything to add? (optional)" maxLength={2000} aria-label="Anything to add" />
      {error && <p className="text-[13px] text-destructive" role="alert">{error}</p>}
      <div className="flex items-center gap-2">
        <button type="submit" disabled={busy} className="rounded-lg bg-primary px-3 py-1.5 text-[13px] font-medium text-primary-foreground disabled:opacity-50">{busy ? "Sending…" : "Send"}</button>
        <button type="button" onClick={onCancel} className="px-1 text-[13px] text-muted-foreground hover:text-foreground">Cancel</button>
      </div>
    </form>
  );
}

function ActionButton({
  label,
  onClick,
  active,
  children,
}: {
  label: string;
  onClick: () => void;
  active?: boolean;
  children: React.ReactNode;
}) {
  return (
    <Tooltip>
      <TooltipTrigger
        onClick={onClick}
        aria-label={label}
        aria-pressed={active}
        className={cn(
          "inline-flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-accent hover:text-foreground",
          active && "bg-accent text-foreground"
        )}
      >
        {children}
      </TooltipTrigger>
      <TooltipContent side="bottom" className="text-xs">
        {label}
      </TooltipContent>
    </Tooltip>
  );
}
