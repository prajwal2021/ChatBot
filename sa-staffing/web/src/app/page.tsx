"use client";
import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { homeFor, useApi, type Me } from "@/lib/api";
import { ErrorBox } from "@/components/ui";

/** `/` sends Ceasar to Students and an SA to My schedule (signed out → /login, via the 401). */
export default function Home() {
  const router = useRouter();
  const { data: me, error } = useApi<Me>("/api/me");
  useEffect(() => {
    if (me) router.replace(homeFor(me.role));
  }, [me, router]);
  return error ? <div className="p-6"><ErrorBox>{error}</ErrorBox></div> : null;
}
