"use client";
import { BookOpenCheck, LayoutGrid, Lock } from "lucide-react";
import Link from "next/link";
import { ProfileMenu } from "@/components/account";

export type Me = { id: number; name: string; is_admin: boolean; personal_kb: boolean; pk_can_create: boolean; pk_only: boolean; team_role: "member" | "manager" | null };
export const TEAM_NOTE = "The dev team can ask about your projects in Team KB, private ones too.";
export const PK_OFF = "Personal KB is not turned on for your account.";

/** The dark bar on top of every Personal KB page, with the profile menu. Personal KB is its own product: the bar
 *  carries its name and opens its home; KB Curation and the list of products are links on the right. Someone who can
 *  only use Personal KB gets no way to curation. */
export function Bar({ me }: { me?: Me }) {
  const link = "flex items-center gap-1.5 rounded-lg px-2 py-1 text-[13px] text-neutral-300 hover:bg-white/10 hover:text-white";
  return (
    <header className="shrink-0 bg-[#161616] text-white">
      <div className="flex items-center gap-2.5 px-4 py-2.5 sm:px-6">
        <Link href="/personal" className="flex items-center gap-2.5">
          <div className="flex size-7 items-center justify-center rounded-lg bg-white text-ink"><Lock className="size-4" /></div>
          <span className="whitespace-nowrap text-[15px] font-semibold tracking-tight">Personal KB</span>
        </Link>
        {me && <span className="ml-2 hidden whitespace-nowrap rounded-full bg-white/10 px-2.5 py-0.5 text-xs text-neutral-300 sm:block">{me.name}</span>}
        <span className="ml-auto" />
        {me && !me.pk_only && <Link href="/" className={link} aria-label="KB Curation"><BookOpenCheck className="size-3.5" /><span className="hidden sm:inline">KB Curation</span></Link>}
        <Link href="/products" className={link} aria-label="All products"><LayoutGrid className="size-3.5" /><span className="hidden md:inline">All products</span></Link>
        <ProfileMenu />
      </div>
    </header>
  );
}
