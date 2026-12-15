"use client";
import { Bell } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { api, useApi } from "@/lib/api";
import { ago, cn } from "@/lib/utils";

type Notice = { id: number; kind: string; title: string; body: string; href: string; seen: boolean; created_at: string };

/** The bell in the side menu: what happened that is yours (assigned, commented, visitor questions, Signal re-checks). */
export function NoticeBell({ className }: { className?: string }) {
  const router = useRouter();
  const { data, reload } = useApi<{ unseen: number; notices: Notice[] }>("/api/notices", 60000);
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const h = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    window.addEventListener("mousedown", h);
    window.addEventListener("keydown", k);
    return () => { window.removeEventListener("mousedown", h); window.removeEventListener("keydown", k); };
  }, []);
  const seen = async (ids?: number[]) => {
    try { await api("/api/notices/seen", { body: ids ? { ids } : {} }); reload(); } catch { /* it stays unread */ }
  };
  const go = (n: Notice) => {
    setOpen(false);
    if (!n.seen) void seen([n.id]);
    if (n.href) router.push(n.href);
  };
  const unseen = data?.unseen ?? 0;
  return (
    <div className={cn("relative", className)} ref={box}>
      <button onClick={() => setOpen((o) => !o)} aria-expanded={open} aria-label={unseen ? `Notifications, ${unseen} unread` : "Notifications"}
        className="flex h-8 w-full items-center gap-2.5 rounded-lg px-2.5 text-left text-[13px] font-medium text-neutral-300 hover:bg-white/10 hover:text-white">
        <Bell className="size-4" strokeWidth={1.8} />
        <span className="flex-1">Notifications</span>
        {unseen > 0 && <span className="rounded-full bg-brand px-1.5 py-px text-[11px] font-semibold tabular-nums text-white">{unseen > 99 ? "99+" : unseen}</span>}
      </button>
      {open && (
        <div className="rise absolute bottom-0 left-full z-40 ml-2 flex max-h-[70vh] w-[360px] flex-col rounded-xl border border-line bg-white text-ink shadow-xl">
          <div className="flex items-center justify-between border-b border-line px-4 py-2.5">
            <span className="text-[13px] font-semibold">Notifications</span>
            {unseen > 0 && <button onClick={() => seen()} className="text-xs text-brand hover:underline">Mark all as read</button>}
          </div>
          <div className="scroll-thin overflow-y-auto">
            {!data ? <p className="px-4 py-6 text-center text-[13px] text-muted">Loading…</p>
              : data.notices.length === 0 ? <p className="px-4 py-6 text-center text-[13px] text-muted">Nothing yet. You&apos;ll hear here when something of yours changes.</p>
              : data.notices.map((n) => (
                <button key={n.id} onClick={() => go(n)} className="flex w-full items-start gap-2.5 border-b border-line px-4 py-2.5 text-left last:border-0 hover:bg-subtle">
                  <span className={cn("mt-1.5 size-2 shrink-0 rounded-full", n.seen ? "bg-transparent" : "bg-brand")} aria-hidden />
                  <span className="min-w-0 flex-1">
                    <span className={cn("block text-[13px]", n.seen ? "text-neutral-600" : "font-medium text-ink")}>{n.title}</span>
                    {n.body && <span className="mt-0.5 line-clamp-2 block text-xs text-muted">{n.body}</span>}
                    <span className="mt-0.5 block text-[11px] text-muted">{ago(n.created_at)}</span>
                  </span>
                </button>
              ))}
          </div>
        </div>
      )}
    </div>
  );
}
