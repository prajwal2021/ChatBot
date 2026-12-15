"use client";
import { ArrowLeft, BookOpenCheck, ClipboardList, FileText, MessagesSquare, Radar, Search } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState, type ReactNode } from "react";
import { useApi } from "@/lib/api";
import { ErrorNote, Loading } from "@/components/ui";

type Hit = { id: number; title: string; text: string; href: string; kb?: string; meta: string };
type Found = { q: string; total: number; articles: Hit[]; topics: Hit[]; visitors: Hit[]; work: Hit[] };
const GROUPS: { key: keyof Omit<Found, "q" | "total">; label: string; icon: ReactNode }[] = [
  { key: "articles", label: "Articles", icon: <FileText className="size-4" /> },
  { key: "topics", label: "Signal topics", icon: <Radar className="size-4" /> },
  { key: "visitors", label: "Visitor comments and requests", icon: <MessagesSquare className="size-4" /> },
  { key: "work", label: "Worklog", icon: <ClipboardList className="size-4" /> },
];

/** One search over everything the person may open: articles, Signal topics, what visitors sent, Worklog. */
export default function SearchPage() {
  return <Suspense fallback={<Loading />}><Inner /></Suspense>;
}

function Inner() {
  const router = useRouter();
  const params = useSearchParams();
  const q = params.get("q") ?? "";
  const back = params.get("from") || "/";
  const [text, setText] = useState(q);
  const found = useApi<Found>(q.trim() ? `/api/search?q=${encodeURIComponent(q)}` : null);
  const d = found.data;
  return (
    <div className="min-h-full bg-subtle">
      <header className="bg-[#161616] text-white">
        <div className="flex items-center gap-2.5 px-6 py-3.5">
          <Link href="/" className="flex items-center gap-2.5">
            <div className="flex size-7 items-center justify-center rounded-lg bg-brand"><BookOpenCheck className="size-4" /></div>
            <span className="text-[15px] font-semibold tracking-tight">KB Curation</span>
          </Link>
          <span className="ml-2 rounded-full bg-white/10 px-2.5 py-0.5 text-xs text-neutral-300">Search</span>
          <Link href={back} className="ml-auto flex items-center gap-1.5 rounded-lg px-2 py-1 text-[13px] text-neutral-300 hover:bg-white/10 hover:text-white"><ArrowLeft className="size-3.5" /> Back</Link>
        </div>
      </header>
      <main className="mx-auto max-w-3xl px-6 py-8">
        <form className="relative" onSubmit={(e) => { e.preventDefault(); router.replace(`/search?q=${encodeURIComponent(text.trim())}${params.get("from") ? `&from=${encodeURIComponent(back)}` : ""}`); }}>
          <Search className="pointer-events-none absolute left-3.5 top-1/2 size-4 -translate-y-1/2 text-muted" />
          <input autoFocus value={text} onChange={(e) => setText(e.target.value)} aria-label="Search everything"
            placeholder="Search articles, Signal topics, visitor requests and Worklog"
            className="h-11 w-full rounded-xl border border-line bg-white pl-10 pr-4 text-[15px] outline-none focus:border-neutral-400" />
        </form>
        {found.error && <ErrorNote>{found.error}</ErrorNote>}
        {!q.trim() ? <p className="mt-6 text-[13px] text-muted">Type a few words. Every word has to appear; you only see what you may open.</p>
          : !d ? (!found.error && <div className="mt-8"><Loading /></div>)
          : d.total === 0 ? <p className="mt-6 text-[13px] text-muted">Nothing matches “{q}”.</p>
          : GROUPS.filter((g) => d[g.key].length > 0).map((g) => (
            <section key={g.key} className="mt-7">
              <h2 className="mb-2 flex items-center gap-2 text-[13px] font-semibold text-neutral-700">{g.icon} {g.label} <span className="font-normal text-muted">{d[g.key].length}</span></h2>
              <div className="divide-y divide-line overflow-hidden rounded-xl border border-line bg-white">
                {d[g.key].map((h) => (
                  <Link key={`${g.key}-${h.id}`} href={h.href} className="block px-4 py-3 hover:bg-subtle">
                    <div className="flex items-baseline gap-2">
                      <span className="min-w-0 flex-1 truncate text-sm font-medium text-ink">{h.title}</span>
                      <span className="shrink-0 text-xs text-muted">{[h.kb, h.meta].filter(Boolean).join(" · ")}</span>
                    </div>
                    {h.text && <p className="mt-0.5 line-clamp-2 text-[13px] text-neutral-600">{h.text}</p>}
                  </Link>
                ))}
              </div>
            </section>
          ))}
      </main>
    </div>
  );
}
