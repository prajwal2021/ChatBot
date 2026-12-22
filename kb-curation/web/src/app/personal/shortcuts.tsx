"use client";
import { Keyboard } from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Modal } from "@/components/ui";

/* Keyboard shortcuts for Personal KB, and the sheet that lists them (press ?). Pages and the side menu listen for the
   events these send, so each piece keeps its own state. Nothing fires while you're typing in a box. */

const LIST: [string[], string][] = [
  [["⌘", "K"], "Search projects, chats and sources"],
  [["/"], "Search, too"],
  [["N"], "New chat (in this project, or an instant one)"],
  [["C"], "Write in the message box"],
  [["⌘", "."], "Show or hide the side menu"],
  [["1", "–", "9"], "Pick an answer when the assistant asks"],
  [["Esc"], "Close a panel or dialog"],
  [["?"], "This list"],
];

export function Shortcuts() {
  const router = useRouter();
  const path = usePathname();
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      const typing = (e.target as HTMLElement).closest?.("input, textarea, select, [contenteditable]");
      if (e.key === "." && (e.metaKey || e.ctrlKey)) { e.preventDefault(); window.dispatchEvent(new Event("pk:rail")); return; }
      if (typing || e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "?") { e.preventDefault(); setOpen((o) => !o); }
      else if (e.key === "n" || e.key === "N") {
        e.preventDefault();
        const m = /^\/personal\/(\d+)/.exec(path);
        if (m) router.push(`/personal/${m[1]}?new=1`); else window.dispatchEvent(new Event("pk:new-chat"));
      } else if (e.key === "c" || e.key === "C") {
        e.preventDefault();
        window.dispatchEvent(new Event("pk:compose"));
      }
    };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [path, router]);
  if (!open) return null;
  return (
    <Modal title="Keyboard shortcuts" width="max-w-md" onClose={() => setOpen(false)}>
      <ul className="divide-y divide-line">
        {LIST.map(([keys, what]) => (
          <li key={what} className="flex items-center justify-between gap-4 py-2 text-[13.5px]">
            <span className="text-neutral-700">{what}</span>
            <span className="flex shrink-0 gap-1">{keys.map((x, i) => x === "–" ? <span key={i} className="text-neutral-400">–</span>
              : <kbd key={i} className="grid min-w-6 place-items-center rounded-md border border-line bg-subtle px-1.5 py-0.5 font-sans text-[12px] font-medium shadow-[0_1px_0_rgba(0,0,0,0.06)]">{x}</kbd>)}</span>
          </li>
        ))}
      </ul>
      <p className="mt-3 flex items-center gap-1.5 text-xs text-muted"><Keyboard className="size-3.5" /> On Windows, use Ctrl for ⌘.</p>
    </Modal>
  );
}
