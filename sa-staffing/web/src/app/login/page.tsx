"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { api, homeFor, nextPage, type Me } from "@/lib/api";
import { AuthCard, Button, ErrorBox, Field } from "@/components/ui";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      const me = await api<Pick<Me, "name" | "role">>("/api/login", { body: { email, password } });
      const next = nextPage();
      router.replace(next === "/" ? homeFor(me.role) : next);
    } catch (e) {
      setErr((e as Error).message);
      setBusy(false);
    }
  };

  return (
    <AuthCard title="Sign in">
      <form onSubmit={submit} className="space-y-4" noValidate>
        <Field label="Email" type="email" autoComplete="username" autoFocus placeholder="you@ttu.edu"
          value={email} onChange={(e) => { setEmail(e.target.value); setErr(null); }} />
        <Field label="Password" type="password" autoComplete="current-password"
          value={password} onChange={(e) => { setPassword(e.target.value); setErr(null); }} />
        <Link href="/forgot" className="block text-right text-xs font-semibold text-brand hover:underline">Forgot password?</Link>
        {err && <ErrorBox>{err}</ErrorBox>}
        <Button type="submit" variant="primary" busy={busy} disabled={!email.trim() || !password} className="h-10 w-full">Sign in</Button>
      </form>
      <p className="mt-5 text-center text-sm text-muted">
        New student? <Link href="/signup" className="font-semibold text-brand hover:underline">Create your account</Link>
      </p>
    </AuthCard>
  );
}
