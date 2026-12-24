"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { api, homeFor, type Me } from "@/lib/api";
import { AuthCard, Button, ErrorBox, Field } from "@/components/ui";

type Step = "email" | "code" | "password";
const SUBTITLE: Record<Step, string> = {
  email: "We'll text a 6-digit code to the phone on your account.",
  code: "If that email has an account, we texted a 6-digit code to the phone on it.",
  password: "Choose a new password, at least 10 characters.",
};

/** Forgot password in three steps. Only the first and last talk to the server: the code is checked together with the
 * new password, so the server never holds a half-finished reset. */
export default function ForgotPage() {
  const router = useRouter();
  const [step, setStep] = useState<Step>("email");
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const edit = (set: (v: string) => void) => (e: { target: { value: string } }) => { set(e.target.value); setErr(null); };

  const sendCode = async () => {
    setBusy(true);
    setErr(null);
    try {
      await api("/api/forgot", { body: { email } });
      setCode("");
      setStep("code");
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (step === "email") return sendCode();
    if (step === "code") return setStep("password");
    if (pw !== pw2) return setErr("Passwords don't match");
    setBusy(true);
    try {
      const me = await api<Pick<Me, "name" | "role">>("/api/reset", { body: { email, code, password: pw } });
      router.replace(homeFor(me.role));
    } catch (e) {
      setErr((e as Error).message); // a bad code says to ask for a new one: the link below does that
      setBusy(false);
    }
  };

  return (
    <AuthCard title="Reset your password" subtitle={SUBTITLE[step]}>
      <form onSubmit={submit} className="space-y-4" noValidate>
        {step === "email" && (
          <Field label="Email" type="email" autoComplete="username" autoFocus placeholder="you@ttu.edu" value={email} onChange={edit(setEmail)} />
        )}
        {step === "code" && (
          <Field label="Code" inputMode="numeric" autoComplete="one-time-code" autoFocus maxLength={6} placeholder="123456"
            value={code} onChange={edit(setCode)} />
        )}
        {step === "password" && (
          <>
            <Field label="New password" type="password" autoComplete="new-password" autoFocus value={pw} onChange={edit(setPw)} />
            <Field label="Repeat it" type="password" autoComplete="new-password" value={pw2} onChange={edit(setPw2)} />
          </>
        )}
        {err && <ErrorBox>{err}</ErrorBox>}
        <Button type="submit" variant="primary" busy={busy} className="h-10 w-full"
          disabled={step === "email" ? !email.trim() : step === "code" ? !/^\d{6}$/.test(code) : !pw || !pw2}>
          {step === "email" ? "Text me a code" : step === "code" ? "Next" : "Save and sign in"}
        </Button>
      </form>
      <p className="mt-5 flex justify-center gap-4 text-sm">
        {step !== "email" && (
          <button type="button" onClick={sendCode} disabled={busy} className="font-semibold text-brand hover:underline">Send a new code</button>
        )}
        <Link href="/login" className="font-semibold text-muted hover:underline">Back to sign in</Link>
      </p>
    </AuthCard>
  );
}
