"use client";
import { Search, X } from "lucide-react";
import { useState } from "react";
import { Avatar, inputCls, Switch } from "@/components/ui";
import { cn } from "@/lib/utils";

/** A project as GET /api/personal/projects and /public give it (people: only in your own list). */
export type Project = {
  id: number; name: string; description: string; is_public: boolean; owner: { id: number; name: string };
  role: "owner" | "member" | "visitor"; can_upload: boolean; can_see_chats: boolean; members: number; files: number; updated_at: string;
  team_can_ask: boolean;   // the owner or a member is on the dev team: Team KB can search it
  instructions?: string;   // the owner's standing instructions to the assistant (not shown to visitors)
  people?: { id: number; name: string }[];
};

export type Member = { user_id: number; name: string; can_upload: boolean; can_see_chats: boolean };

/** The people in a project and their two switches. Used by New project and the Team drawer; `disabled` shows it read-only. */
export function TeamPicker({ value, onChange, people, disabled }: { value: Member[]; onChange: (m: Member[]) => void; people: { id: number; name: string }[]; disabled?: boolean }) {
  const [q, setQ] = useState("");
  const find = q.trim().toLowerCase();
  const matches = find ? people.filter((p) => !value.some((m) => m.user_id === p.id) && p.name.toLowerCase().includes(find)).slice(0, 6) : [];
  const set = (id: number, patch: Partial<Member>) => onChange(value.map((m) => (m.user_id === id ? { ...m, ...patch } : m)));
  return (
    <div>
      {!disabled && (
        <div className="relative">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-3.5 -translate-y-1/2 text-neutral-400" />
          <input className={cn(inputCls, "pl-8")} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Add someone by name" aria-label="Add someone by name" />
          {find && (
            <div className="absolute inset-x-0 top-full z-10 mt-1 overflow-hidden rounded-[10px] border border-line bg-white shadow-lg">
              {matches.length ? matches.map((p) => (
                <button key={p.id} type="button" className="flex w-full items-center gap-2 px-3 py-1.5 text-left text-[13px] hover:bg-subtle"
                  onClick={() => { onChange([...value, { user_id: p.id, name: p.name, can_upload: false, can_see_chats: false }]); setQ(""); }}>
                  <Avatar id={p.id} name={p.name} className="size-6 text-[10px]" />{p.name}
                </button>
              )) : <p className="px-3 py-2 text-xs text-muted">Nobody by that name. Admins add accounts on the Users page.</p>}
            </div>
          )}
        </div>
      )}
      {value.length > 0 && (
        <div className="mt-2 divide-y divide-line">
          {value.map((m) => (
            <div key={m.user_id} className="flex flex-wrap items-center gap-x-4 gap-y-2 py-2.5">
              <Avatar id={m.user_id} name={m.name} className="size-7" />
              <span className="min-w-0 flex-1 truncate text-[13px] font-medium">{m.name}</span>
              <Switch on={m.can_upload} disabled={disabled} onChange={(on) => set(m.user_id, { can_upload: on })} label="Add files" />
              <Switch on={m.can_see_chats} disabled={disabled} onChange={(on) => set(m.user_id, { can_see_chats: on })} label="See team chats" />
              {!disabled && (
                <button type="button" aria-label={`Remove ${m.name}`} onClick={() => onChange(value.filter((x) => x.user_id !== m.user_id))}
                  className="rounded-md p-1 text-neutral-400 hover:bg-neutral-100 hover:text-ink"><X className="size-3.5" /></button>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
