"use client";

/** A citation as the ask endpoints return it. by and project: who added the source, and where. */
export type Cite = { n: number; source_id: number; title: string; snippet: string; by?: string; project?: string;
  atlas?: { thread: number; item?: number } };

/** The answer text with **bold**, line breaks and its [n] citations as buttons. */
export function Answer({ text, cites, onCite }: { text: string; cites: Cite[]; onCite: (c: Cite) => void }) {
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
