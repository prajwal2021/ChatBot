"use client";
import { useApi } from "@/lib/api";

export type Role = "admin" | "kb_owner" | "member";

/** The signed-in person, as /api/me gives it. */
export type Me = {
  id: number; name: string; email: string | null; role: Role; is_admin: boolean;
  personal_kb: boolean; pk_can_create: boolean; pk_only: boolean; team_role: "member" | "manager" | null;
  orbit: boolean;                                   // Orbit & Worklog are open to them
  owns: string[];                                   // keys of the knowledge bases they run end to end (release, publish, settings)
  kbs: { key: string; name: string; whole: boolean }[];   // every knowledge base they can open
  must_change_password: boolean;
  logs?: boolean;                                   // may open Logs (KB_LOGS_VIEWERS)
  created_at: string;
  kb_view_only: boolean;                            // sees their knowledge bases, changes nothing in them
  agentscope: boolean;                              // AgentScope is open to them
};

export const ROLE_LABEL: Record<Role, string> = { admin: "Admin", kb_owner: "KB owner", member: "Member" };
export const ROLE_HINT: Record<Role, string> = {
  admin: "Every knowledge base, every feature, and manages users.",
  kb_owner: "Runs only their own knowledge bases: review, release, publish, the chatbot and support site. Personal KB if it is switched on. No Orbit, Worklog or Team KB.",
  member: "Reviews the knowledge bases or categories they are given; admins release. Personal KB, Orbit and Worklog with their switches.",
};

export const useMe = () => useApi<Me>("/api/me");

/** May run this knowledge base end to end: admins, and its KB owner. */
export const runs = (me: Me | undefined, bot: string) => !!me && (me.is_admin || me.owns.includes(bot));

export const initials = (name: string) =>
  name.split(/[\s@._-]+/).filter(Boolean).slice(0, 2).map((w) => w[0]!.toUpperCase()).join("") || "?";
