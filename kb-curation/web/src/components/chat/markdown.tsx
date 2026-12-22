"use client";
import "katex/dist/katex.min.css";
import "highlight.js/styles/github-dark.css";
import { AlertTriangle, Check, Copy, ExternalLink, FileText, Info, Lightbulb, MessageSquareWarning, OctagonAlert } from "lucide-react";
import { Children, cloneElement, isValidElement, useEffect, useRef, useState, type ReactElement, type ReactNode } from "react";
import { createPortal } from "react-dom";
import ReactMarkdown from "react-markdown";
import rehypeHighlight from "rehype-highlight";
import rehypeKatex from "rehype-katex";
import Link from "next/link";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import { cn } from "@/lib/utils";

/* An assistant's answer laid out the way Claude lays them out: clear headings and lists, tables, code blocks with their
   language and a Copy button, math, callout boxes (> [!NOTE] …) and numbered citation chips that preview their passage
   on hover and open it on click. Safe to render while the answer is still streaming in. */

export type CiteRef = { n: number; source_id: number; title: string; snippet: string; by?: string; project?: string;
  atlas?: { thread: number; item?: number } };          // from Atlas: opens that conversation, at the item's words when it has one

/** Make half-written Markdown render cleanly: close an open code block, drop a citation still being typed ("[1"),
 *  turn [1, 2] into [1][2], and \( \) / \[ \] math into $$ form. */
export function prepare(text: string, streaming: boolean, atlas = false): string {
  let t = text
    .replace(/\\\[([\s\S]+?)\\\]/g, (_, m) => `\n$$\n${m.trim()}\n$$\n`)
    .replace(/\\\(([\s\S]+?)\\\)/g, (_, m) => `$$${m.trim()}$$`)
    .replace(/\[(\d{1,3}(?:\s*,\s*\d{1,3})+)\]/g, (_, list: string) => list.split(",").map((n) => `[${n.trim()}]`).join(""));
  // a closing "Sources:" / "Citations:" list repeats the cards shown under the answer
  t = t.replace(/\n+\s*(?:\*\*|#+\s*)?(?:sources|citations|references)(?:\*\*)?:?(?:\*\*)?\s*\n(?:\s*(?:[-*]|\d+\.)?\s*\[\d{1,3}\]:?.*(?:\n|$))+\s*$/i, "");
  if (streaming) {
    if ((t.match(/^```/gm) ?? []).length % 2 === 1) t += "\n```";
    t = t.replace(/\[\d{0,3}$/, "");
  }
  // a bare "thread 12", "project 3" or "item 45" becomes a link into Atlas too (not inside code or an existing link)
  if (atlas) t = t.replace(/(```[\s\S]*?```|`[^`\n]*`|\[[^\]\n]*\]\([^)\n]*\))|\b(thread|project|item) (\d{1,9})\b/gi,
    (m, skip: string | undefined, kind: string, id: string) => (skip ? m : `[${m}](#atlas-${kind.toLowerCase()}-${id})`));
  // [n] becomes a citation link, except a Markdown link ([n](…)) or a reference definition at the start of a line ([n]: url)
  return t.replace(/\[(\d{1,3})\](?!\()/g, (m, n: string, at: number, all: string) => {
    const lineStart = all.lastIndexOf("\n", at - 1) + 1;
    return all[at + m.length] === ":" && !all.slice(lineStart, at).trim() ? m : `[${n}](#cite-${n})`;
  });
}

function textOf(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  if (isValidElement(node)) return textOf((node.props as { children?: ReactNode }).children);
  return "";
}

function CodeBlock({ children }: { children: ReactNode }) {
  const [copied, setCopied] = useState(false);
  const code = Children.toArray(children)[0];
  const cls = isValidElement(code) ? String((code.props as { className?: string }).className ?? "") : "";
  const lang = /language-([\w+#-]+)/.exec(cls)?.[1];
  const copy = async () => {
    await navigator.clipboard.writeText(textOf(children).replace(/\n$/, ""));
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };
  return (
    <div className="group/code my-4 overflow-hidden rounded-xl border border-neutral-800 bg-[#0d1117]">
      <div className="flex items-center justify-between border-b border-white/10 bg-white/[0.04] px-3.5 py-1.5">
        <span className="font-mono text-[11.5px] text-neutral-400">{lang ?? "text"}</span>
        <button type="button" onClick={copy} className="flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11.5px] text-neutral-400 hover:bg-white/10 hover:text-white">
          {copied ? <><Check className="size-3" /> Copied</> : <><Copy className="size-3" /> Copy</>}
        </button>
      </div>
      <pre className="scroll-thin overflow-x-auto p-4 text-[13px] leading-relaxed text-neutral-100 [&_code]:!bg-transparent [&_code]:!p-0">{children}</pre>
    </div>
  );
}

const CALLOUTS = {
  NOTE: { icon: Info, label: "Note", cls: "border-blue-200 bg-blue-50/70 text-blue-950", ic: "text-blue-600" },
  TIP: { icon: Lightbulb, label: "Tip", cls: "border-emerald-200 bg-emerald-50/70 text-emerald-950", ic: "text-emerald-600" },
  IMPORTANT: { icon: MessageSquareWarning, label: "Important", cls: "border-violet-200 bg-violet-50/70 text-violet-950", ic: "text-violet-600" },
  WARNING: { icon: AlertTriangle, label: "Warning", cls: "border-amber-200 bg-amber-50/80 text-amber-950", ic: "text-amber-600" },
  CAUTION: { icon: OctagonAlert, label: "Caution", cls: "border-orange-200 bg-orange-50/80 text-orange-950", ic: "text-orange-600" },
} as const;

/** > [!NOTE] … becomes a coloured box; any other quote stays a quote. */
function Quote({ children }: { children: ReactNode }) {
  const kids = Children.toArray(children).filter((c) => !(typeof c === "string" && !c.trim()));
  const first = kids[0];
  if (isValidElement(first)) {
    const inner = Children.toArray((first.props as { children?: ReactNode }).children);
    const lead = typeof inner[0] === "string" ? inner[0] : "";
    const m = /^\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*/i.exec(lead);
    if (m) {
      const c = CALLOUTS[m[1].toUpperCase() as keyof typeof CALLOUTS];
      const rest = [lead.slice(m[0].length), ...inner.slice(1)];
      const body = [cloneElement(first as ReactElement<{ children?: ReactNode }>, { key: "first" }, ...rest), ...kids.slice(1)];
      return (
        <div className={cn("my-4 rounded-xl border px-4 py-3", c.cls)}>
          <p className={cn("mb-1 flex items-center gap-1.5 text-[12px] font-semibold uppercase tracking-wide", c.ic)}><c.icon className="size-3.5" /> {c.label}</p>
          <div className="[&>p:first-child]:mt-0 [&>p]:my-1.5">{body}</div>
        </div>
      );
    }
  }
  return <blockquote className="my-4 border-l-[3px] border-neutral-300 pl-4 text-neutral-600">{children}</blockquote>;
}

/** A numbered citation chip. Hover shows the passage; click opens it beside the chat. */
export function CiteChip({ c, n, onOpen }: { c?: CiteRef; n: number; onOpen?: (c: CiteRef) => void }) {
  const [at, setAt] = useState<{ x: number; y: number; below: boolean } | null>(null);   // where the preview shows, on screen
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const chip = useRef<HTMLButtonElement>(null);
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);
  useEffect(() => {                                           // the preview is fixed on screen: close it when the page moves
    if (!at) return;
    const close = () => setAt(null);
    window.addEventListener("scroll", close, true);
    window.addEventListener("resize", close);
    return () => { window.removeEventListener("scroll", close, true); window.removeEventListener("resize", close); };
  }, [at]);
  if (!c) return <span className="mx-[1px] inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-md bg-neutral-100 px-1 align-[2px] text-[10.5px] font-semibold text-neutral-400">{n}</span>;
  const enter = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      const r = chip.current?.getBoundingClientRect();
      if (!r) return;
      const below = r.top < 220;                              // too near the top of the window: open downwards
      setAt({ x: Math.min(Math.max(r.left + r.width / 2, 172), window.innerWidth - 172), y: below ? r.bottom + 8 : r.top - 8, below });
    }, 180);
  };
  const leave = () => { if (timer.current) clearTimeout(timer.current); timer.current = setTimeout(() => setAt(null), 140); };
  // shown at the top of the page (a portal), so a table or code block that scrolls sideways can't cut it off
  return (
    <span className="relative inline-block" onMouseEnter={enter} onMouseLeave={leave}>
      <button ref={chip} type="button" onClick={() => onOpen?.(c)} onFocus={enter} onBlur={leave} aria-label={`Source ${c.n}: ${c.title}`}
        className="mx-[1px] inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-md border border-neutral-200 bg-neutral-50 px-1 align-[2px] text-[10.5px] font-semibold text-neutral-600 no-underline transition-colors hover:border-brand hover:bg-brand hover:text-white">
        {c.n}
      </button>
      {at && createPortal(
        <span role="tooltip" onMouseEnter={() => timer.current && clearTimeout(timer.current)} onMouseLeave={leave}
          style={{ left: at.x, top: at.y, transform: `translate(-50%, ${at.below ? "0" : "-100%"})` }}
          className="fixed z-[60] block w-80 rounded-xl border border-line bg-white p-3 text-left shadow-[0_12px_32px_-12px_rgba(0,0,0,0.25)]">
          <span className="flex items-center gap-1.5 text-[12px] font-semibold text-ink">
            <FileText className="size-3.5 shrink-0 text-blue-600" /><span className="truncate">{c.title}</span>
          </span>
          {(c.by || c.project) && <span className="mt-0.5 block truncate text-[11px] text-muted">{[c.project, c.by && `added by ${c.by}`].filter(Boolean).join(" · ")}</span>}
          <span className="mt-2 line-clamp-5 block border-l-2 border-amber-300 pl-2 text-[12.5px] font-normal leading-relaxed text-neutral-700">{c.snippet}</span>
          {onOpen && <button type="button" onClick={() => { setAt(null); onOpen(c); }} className="mt-2 flex items-center gap-1 text-[11.5px] font-medium text-brand hover:underline"><ExternalLink className="size-3" /> {c.atlas ? "Open this conversation in Atlas" : "Open in source"}</button>}
        </span>, document.body)}
    </span>
  );
}

/** The answer. `streaming`: still being written (half-finished Markdown is tidied, a caret shows at the end). */
/** A reference into Atlas written by the assistant (#atlas-thread-12, #atlas-project-3, #atlas-item-45): opens that
 *  conversation, project, or the conversation at the words the item came from. */
const ATLAS_REF = /^#atlas-(thread|project|item)-(\d+)$/;

export function RichMarkdown({ text, cites = [], onCite, streaming, atlas }: { text: string; cites?: CiteRef[]; onCite?: (c: CiteRef) => void; streaming?: boolean;
  atlas?: boolean }) {
  const by = new Map(cites.map((c) => [c.n, c]));
  return (
    <div className={cn("rich text-[15px] leading-[1.7] text-neutral-800", streaming && "rich-streaming")}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm, [remarkMath, { singleDollarTextMath: false }]]}
        rehypePlugins={[[rehypeHighlight, { detect: false, ignoreMissing: true }], [rehypeKatex, { throwOnError: false, strict: "ignore" }]]}
        components={{
          a: ({ href, children }) => {
            const m = /^#cite-(\d+)$/.exec(href ?? "");
            if (m) return <CiteChip n={Number(m[1])} c={by.get(Number(m[1]))} onOpen={onCite} />;
            const ref = ATLAS_REF.exec(href ?? "");
            if (ref) return <Link href={`/personal/atlas?${ref[1]}=${ref[2]}`} title={`Open this ${ref[1] === "thread" ? "conversation" : ref[1]} in Atlas`}
              className="rounded-[5px] bg-blue-50 px-1 py-px font-medium text-blue-800 underline decoration-blue-300 underline-offset-2 hover:bg-blue-100 hover:decoration-blue-600">{children}</Link>;
            return <a href={href} target="_blank" rel="noreferrer noopener" className="font-medium text-brand underline decoration-brand/30 underline-offset-2 hover:decoration-brand">{children}</a>;
          },
          p: ({ children }) => <p className="my-3 first:mt-0 last:mb-0">{children}</p>,
          strong: ({ children }) => <strong className="font-semibold text-ink">{children}</strong>,
          ul: ({ children, className }) => <ul className={cn("my-3 space-y-1.5 pl-6", className?.includes("contains-task-list") ? "list-none pl-1" : "list-disc marker:text-neutral-400")}>{children}</ul>,
          ol: ({ children }) => <ol className="my-3 list-decimal space-y-1.5 pl-6 marker:font-medium marker:text-neutral-500">{children}</ol>,
          li: ({ children }) => <li className="pl-1 [&>p]:my-1">{children}</li>,
          h1: ({ children }) => <h2 className="mb-3 mt-7 text-[20px] font-semibold tracking-tight text-ink first:mt-0">{children}</h2>,
          h2: ({ children }) => <h3 className="mb-2.5 mt-6 text-[17px] font-semibold tracking-tight text-ink first:mt-0">{children}</h3>,
          h3: ({ children }) => <h4 className="mb-2 mt-5 text-[15px] font-semibold text-ink first:mt-0">{children}</h4>,
          h4: ({ children }) => <h5 className="mb-1.5 mt-4 text-[14px] font-semibold text-ink first:mt-0">{children}</h5>,
          blockquote: ({ children }) => <Quote>{children}</Quote>,
          hr: () => <hr className="my-6 border-line" />,
          table: ({ children }) => <div className="scroll-thin my-4 overflow-x-auto rounded-xl border border-line"><table className="w-full border-collapse text-[13.5px]">{children}</table></div>,
          thead: ({ children }) => <thead className="bg-subtle">{children}</thead>,
          tr: ({ children }) => <tr className="border-b border-line last:border-b-0 even:bg-neutral-50/60">{children}</tr>,
          th: ({ children }) => <th className="px-3.5 py-2 text-left text-[12.5px] font-semibold text-neutral-700">{children}</th>,
          td: ({ children }) => <td className="px-3.5 py-2 align-top">{children}</td>,
          pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
          code: ({ className, children }) => className ? <code className={className}>{children}</code>
            : <code className="rounded-md bg-neutral-100 px-1.5 py-0.5 font-mono text-[13px] text-rose-700">{children}</code>,
          input: ({ checked }) => <input type="checkbox" checked={!!checked} readOnly className="mr-2 size-3.5 translate-y-[2px] accent-ink" />,
        }}>
        {prepare(text, !!streaming, !!atlas)}
      </ReactMarkdown>
    </div>
  );
}
