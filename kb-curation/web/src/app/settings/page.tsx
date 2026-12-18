"use client";
import { ArrowLeft, BookOpenCheck } from "lucide-react";
import Link from "next/link";
import { Suspense } from "react";
import { AccountSettings, ProfileMenu } from "@/components/account";
import { Loading, PageHeader, ToastProvider } from "@/components/ui";
import { useMe } from "@/lib/me";

/** Settings outside any knowledge base: from the profile menu on the home page and in Personal KB, and where someone
 *  whose password an admin set lands first. */
export default function SettingsPage() {
  return <ToastProvider><Suspense fallback={<Loading />}><Inner /></Suspense></ToastProvider>;
}

function Inner() {
  const { data: me } = useMe();
  const home = me?.pk_only ? "/personal" : "/";
  return (
    <div className="min-h-full bg-subtle">
      <header className="bg-[#161616] text-white">
        <div className="flex items-center gap-2.5 px-6 py-2.5 lg:px-8">
          <Link href={home} className="flex items-center gap-2.5">
            <div className="flex size-7 items-center justify-center rounded-lg bg-brand"><BookOpenCheck className="size-4" /></div>
            <span className="text-[15px] font-semibold tracking-tight">KB Curation</span>
          </Link>
          <span className="ml-2 rounded-full bg-white/10 px-2.5 py-0.5 text-xs text-neutral-300">Settings</span>
          <span className="ml-auto" />
          {me && !me.must_change_password && (
            <Link href={home} className="flex items-center gap-1.5 rounded-lg px-2 py-1 text-[13px] text-neutral-300 hover:bg-white/10 hover:text-white">
              <ArrowLeft className="size-3.5" /> Back
            </Link>
          )}
          <ProfileMenu />
        </div>
      </header>
      <main className="mx-auto max-w-[1120px] px-6 py-8 lg:px-8">
        <PageHeader title="Settings" description="Your account and password." />
        <AccountSettings />
      </main>
    </div>
  );
}
