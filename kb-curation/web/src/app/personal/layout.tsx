"use client";
import { Suspense } from "react";
import { useApi } from "@/lib/api";
import { ToastProvider } from "@/components/ui";
import { Bar, type Me } from "./bar";
import { CommandPalette, Rail } from "./rail";
import { Shortcuts } from "./shortcuts";

/** Every Personal KB page: the dark bar on top, the side menu (chats from every project) on the left, ⌘K anywhere. */
export default function PersonalLayout({ children }: { children: React.ReactNode }) {
  const me = useApi<Me>("/api/me");
  const on = !!me.data?.personal_kb;
  return (
    <ToastProvider>
      <div className="flex h-full flex-col">
        <div className="print:hidden"><Bar me={me.data} /></div>
        <div className="flex min-h-0 flex-1">
          {on && <div className="flex print:hidden"><Suspense><Rail me={me.data} /></Suspense></div>}
          <div className="relative min-h-0 min-w-0 flex-1">{children}</div>
        </div>
      </div>
      {on && <CommandPalette me={me.data} />}
      {on && <Suspense><Shortcuts /></Suspense>}
    </ToastProvider>
  );
}
