"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { api, homeFor } from "@/lib/api";
import { AuthCard, Button, ErrorBox, Field } from "@/components/ui";

const EMPTY = { name: "", email: "", phone: "", password: "" };

export default function SignupPage() {
  const router = useRouter();
  const [f, setF] = useState(EMPTY);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: keyof typeof EMPTY) => (e: { target: { value: string } }) => { setF({ ...f, [k]: e.target.value }); setErr(null); };
  const filled = Object.values(f).every((v) => v.trim());

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      await api("/api/signup", { body: f }); // signs them in too
      router.replace(homeFor("sa"));
    } catch (e) {
      setErr((e as Error).message); // e.g. "Ceasar hasn't added this email yet. Ask him to add you."
      setBusy(false);
    }
  };

  return (
    <AuthCard title="Create your account" subtitle="Use the email Ceasar added you with.">
      <form onSubmit={submit} className="space-y-4" noValidate>
        <Field label="Full name" autoComplete="name" autoFocus placeholder="Maria Lopez" value={f.name} onChange={set("name")} />
        <Field label="Email" type="email" autoComplete="email" placeholder="maria.lopez@ttu.edu" value={f.email} onChange={set("email")} />
        <Field label="Mobile phone" type="tel" inputMode="tel" autoComplete="tel-national" placeholder="806 555 0101"
          hint="10 digits. Shift texts go to this number." value={f.phone} onChange={set("phone")} />
        <Field label="Password" type="password" autoComplete="new-password" hint="At least 10 characters."
          value={f.password} onChange={set("password")} />
        {err && <ErrorBox>{err}</ErrorBox>}
        <Button type="submit" variant="primary" busy={busy} disabled={!filled} className="h-10 w-full">Create account</Button>
        <p className="text-center text-xs text-muted">By signing up, you agree to receive text messages from your manager.</p>
      </form>
      <p className="mt-5 text-center text-sm text-muted">
        Already have an account? <Link href="/login" className="font-semibold text-brand hover:underline">Sign in</Link>
      </p>
    </AuthCard>
  );
}
