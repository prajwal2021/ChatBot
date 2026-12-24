"use client";
import { LogOut, Settings } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, type ReactNode } from "react";
import { api, BASE, homeFor, useApi, type Me } from "@/lib/api";
import { cn } from "@/lib/utils";
import { Brand, ErrorBox, Toaster } from "./ui";

const TABS: Record<Me["role"], { href: string; label: string }[]> = {
  manager: [{ href: "/students", label: "Students" }, { href: "/schedule", label: "Schedule" }],
  sa: [{ href: "/my-shifts", label: "My shifts" }, { href: "/my-schedule", label: "When I'm free" }],
};

/** Signed-in pages: black top bar with a scarlet edge, tabs for the person's role, sign out.
 *  `role` is who the page is for; anyone else is sent to their own home page. No `role` = any signed-in person. */
export function Shell({ role, children }: { role?: Me["role"]; children: ReactNode }) {
  const path = usePathname();
  const { data: me, error } = useApi<Me>("/api/me"); // a 401 here sends the browser to /login
  const wrongPage = me && role && me.role !== role;
  useEffect(() => {
    if (wrongPage) window.location.replace(BASE + homeFor(me.role));
  }, [wrongPage, me]);

  const signOut = async () => {
    try {
      await api("/api/logout", { method: "POST" });
    } finally {
      window.location.assign(`${BASE}/login`);
    }
  };

  return (
    <Toaster>
      <header className="flex h-[52px] items-center gap-3 border-b-[3px] border-brand bg-black px-3 sm:gap-6 sm:px-5 text-white">
        <Brand dark />
        <nav className="flex h-full gap-3 sm:gap-5">
          {me && TABS[me.role].map((t) => (
            <Link key={t.href} href={t.href}
              className={cn("-mb-[3px] flex items-center whitespace-nowrap border-b-2 text-sm font-semibold",
                path === t.href ? "border-brand text-white" : "border-transparent text-neutral-400 hover:text-white")}>
              {t.label}
            </Link>
          ))}
        </nav>
        {me && (
          <div className="ml-auto flex items-center gap-1 text-sm sm:gap-3 text-neutral-300">
            <span className="hidden sm:inline">{me.name}</span>
            <Link href="/settings" aria-label="Settings" className={cn("flex items-center gap-1.5 rounded-md px-2 py-1 hover:bg-white/10 hover:text-white", path === "/settings" ? "text-white" : "text-neutral-400")}>
              <Settings className="size-4" /><span className="hidden sm:inline">Settings</span>
            </Link>
            <button onClick={signOut} aria-label="Sign out" className="flex items-center gap-1.5 rounded-md px-2 py-1 text-neutral-400 hover:bg-white/10 hover:text-white">
              <LogOut className="size-4" /><span className="hidden sm:inline">Sign out</span>
            </button>
          </div>
        )}
      </header>
      <main className="mx-auto w-full max-w-[1180px] px-4 py-6 sm:px-6">
        {error && <ErrorBox>{error}</ErrorBox>}
        {me && !wrongPage && children}
      </main>
    </Toaster>
  );
}
