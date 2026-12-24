"use client";
import { AlertCircle, Loader2, X } from "lucide-react";
import { createContext, useCallback, useContext, useState, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode } from "react";
import { cn } from "@/lib/utils";

// ── Button ───────────────────────────────────────────────────────────────────
type BtnProps = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "ghost" | "plain"; busy?: boolean };
export function Button({ variant = "plain", busy, className, children, disabled, ...p }: BtnProps) {
  return (
    <button
      {...p}
      disabled={disabled || busy}
      className={cn(
        "inline-flex h-9 items-center justify-center gap-1.5 whitespace-nowrap rounded-lg px-3.5 text-sm font-semibold transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand disabled:opacity-50",
        variant === "primary" && "bg-brand text-white hover:bg-brand-dark",
        variant === "ghost" && "border-[1.5px] border-brand bg-white text-brand hover:bg-brand-soft",
        variant === "plain" && "border border-neutral-300 bg-white text-ink hover:bg-subtle",
        className,
      )}
    >
      {busy && <Loader2 className="size-3.5 animate-spin" />}
      {children}
    </button>
  );
}

// ── Status pill: green/amber only for status ─────────────────────────────────
const TONES = { ok: "bg-emerald-50 text-emerald-700", wait: "bg-amber-50 text-amber-700", muted: "bg-neutral-100 text-neutral-600" } as const;
export function Pill({ tone, children }: { tone: keyof typeof TONES; children: ReactNode }) {
  return <span className={cn("inline-flex h-[22px] items-center rounded-full px-2.5 text-xs font-bold whitespace-nowrap", TONES[tone])}>{children}</span>;
}

export function Card({ className, children }: { className?: string; children: ReactNode }) {
  return <div className={cn("rounded-xl border border-line bg-white", className)}>{children}</div>;
}

// ── Forms ────────────────────────────────────────────────────────────────────
export const inputCls =
  "h-10 w-full rounded-lg border border-neutral-300 bg-white px-3 text-sm outline-none placeholder:text-neutral-400 focus:border-brand focus:ring-2 focus:ring-brand/20";

export function Field({ label, hint, ...p }: InputHTMLAttributes<HTMLInputElement> & { label: string; hint?: string }) {
  return (
    <label className="block">
      <span className="mb-1 block text-[13px] font-semibold">{label}</span>
      <input {...p} className={cn(inputCls, p.className)} />
      {hint && <span className="mt-1 block text-xs text-muted">{hint}</span>}
    </label>
  );
}

export function ErrorBox({ children }: { children: ReactNode }) {
  return (
    <div role="alert" className="flex gap-2 rounded-lg border border-orange-200 bg-orange-50 px-3 py-2.5 text-[13px] text-orange-800">
      <AlertCircle className="mt-0.5 size-4 shrink-0" />
      <span>{children}</span>
    </div>
  );
}

/** The TTU badge + app name, used on the top bar and on the sign-in pages. */
export function Brand({ dark }: { dark?: boolean }) {
  return (
    <span className={cn("flex items-center gap-2 text-[15px] font-extrabold", dark ? "text-white" : "text-ink")}>
      <span className="rounded bg-brand px-1.5 py-px text-xs font-extrabold text-white">TTU</span>
      <span className={cn(dark && "hidden sm:inline")}>SA Staffing</span>{/* top bar on a phone: badge only, so the tabs fit on one line */}
    </span>
  );
}

/** Centered card on the gray background, for Log in and Sign up. */
export function AuthCard({ title, subtitle, children }: { title: string; subtitle?: string; children: ReactNode }) {
  return (
    <main className="flex min-h-full items-center justify-center px-4 py-10">
      <div className="w-full max-w-[400px] rounded-xl border border-line border-t-4 border-t-brand bg-white p-7 shadow-sm">
        <div className="mb-5 flex justify-center"><Brand /></div>
        <h1 className="text-center text-xl font-bold">{title}</h1>
        {subtitle && <p className="mt-1 text-center text-sm text-muted">{subtitle}</p>}
        <div className="mt-6">{children}</div>
      </div>
    </main>
  );
}

// ── Dialog: closes on Escape, the ✕, or a click outside ───────────────────────
export function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  return (
    <div className="fixed inset-0 z-40 flex items-center justify-center bg-black/40 px-4" onMouseDown={(e) => e.target === e.currentTarget && onClose()}
      onKeyDown={(e) => e.key === "Escape" && onClose()} role="dialog" aria-modal="true" aria-label={title}>
      <Card className="rise w-full max-w-[420px] p-6">
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-lg font-bold">{title}</h2>
          <button onClick={onClose} aria-label="Close" className="rounded-md p-1 text-neutral-500 hover:bg-subtle"><X className="size-4" /></button>
        </div>
        {children}
      </Card>
    </div>
  );
}

/** "Are you sure?" in the app's own style. Cancel has focus, so Enter never confirms by accident. */
export function Confirm({ title, children, ok, onOk, onClose }: { title: string; children: ReactNode; ok: string; onOk: () => void; onClose: () => void }) {
  return (
    <Modal title={title} onClose={onClose}>
      <div className="text-sm text-muted">{children}</div>
      <div className="mt-5 flex justify-end gap-2">
        <Button autoFocus onClick={onClose}>Cancel</Button>
        <Button variant="primary" onClick={() => { onClose(); onOk(); }}>{ok}</Button>
      </div>
    </Modal>
  );
}

// ── Toasts: short confirmations at the bottom of the screen ──────────────────
const ToastCtx = createContext<(msg: string) => void>(() => {});
export const useToast = () => useContext(ToastCtx);
export function Toaster({ children }: { children: ReactNode }) {
  const [msg, setMsg] = useState<string | null>(null);
  const show = useCallback((m: string) => {
    setMsg(m);
    setTimeout(() => setMsg((cur) => (cur === m ? null : cur)), 2200);
  }, []);
  return (
    <ToastCtx.Provider value={show}>
      {children}
      {msg && (
        <div role="status" className="rise fixed bottom-5 left-1/2 z-50 -translate-x-1/2 rounded-lg bg-ink px-4 py-2.5 text-sm font-semibold text-white shadow-lg">
          {msg}
        </div>
      )}
    </ToastCtx.Provider>
  );
}
