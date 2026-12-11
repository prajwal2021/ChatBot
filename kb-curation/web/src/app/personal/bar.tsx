"use client";
import { ArrowLeft, BookOpenCheck, Lock, LogOut } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api";

export type Me = { id: number; name: string; is_admin: boolean; personal_kb: boolean; pk_can_create: boolean; pk_only: boolean; team_role: "member" | "manager" | null };
export const TEAM_NOTE = "The dev team can ask about your projects in Team KB, private ones too.";
export const PK_OFF = "Personal KB is not turned on for your account.";

/** The dark bar on top of every Personal KB page. Someone who can only use Personal KB gets Sign out, not a way back to curation. */
export function Bar({ me }: { me?: Me }) {
  const router = useRouter();
  const logout = async () => {
    try { await api("/api/logout", { body: {} }); } catch { /* signed out already */ }
    router.replace("/login");
  };
  const link = "ml-auto flex items-center gap-1.5 rounded-lg px-2 py-1 text-[13px] text-neutral-300 hover:bg-white/10 hover:text-white";
  return (
    <header className="shrink-0 bg-[#161616] text-white">
      <div className="flex items-center gap-2.5 px-6 py-3.5">
        <Link href={me?.pk_only ? "/personal" : "/"} className="flex items-center gap-2.5">
          <div className="flex size-7 items-center justify-center rounded-lg bg-brand"><BookOpenCheck className="size-4" /></div>
          <span className="text-[15px] font-semibold tracking-tight">KB Curation</span>
        </Link>
        <span className="ml-2 flex items-center gap-1.5 rounded-full bg-white/10 px-2.5 py-0.5 text-xs text-neutral-300"><Lock className="size-3" /> Personal KB{me ? ` · ${me.name}` : ""}</span>
        {!me ? null : me.pk_only
          ? <button onClick={logout} className={link}><LogOut className="size-3.5" /> Sign out</button>
          : <Link href="/" className={link}><ArrowLeft className="size-3.5" /> All knowledge bases</Link>}
      </div>
    </header>
  );
}
