"use client";
import { useState, type FormEvent } from "react";
import { Shell } from "@/components/shell";
import { Button, Card, ErrorBox, Field, useToast } from "@/components/ui";
import { api, useApi, type Me } from "@/lib/api";
import { showPhone } from "@/lib/utils";

export default function SettingsPage() {
  return (
    <Shell>
      <Settings />
    </Shell>
  );
}

function Settings() {
  const { data: me, setData } = useApi<Me>("/api/me");
  return (
    <div className="mx-auto flex max-w-[560px] flex-col gap-5">
      <h1 className="text-xl font-bold">Settings</h1>
      <Password />
      {me && <Phone current={me.phone} onSaved={(phone) => setData({ ...me, phone })} />}
      {me?.role === "manager" && <Gaps />}
    </div>
  );
}

function Password() {
  const toast = useToast();
  const [f, setF] = useState({ current: "", next: "", again: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (f.next !== f.again) return setError("The new passwords don't match");
    setBusy(true);
    setError(null);
    try {
      await api("/api/me/password", { method: "POST", body: { current: f.current, new: f.next } });
      setF({ current: "", next: "", again: "" });
      toast("Password changed");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="p-5">
      <h2 className="mb-3 text-base font-bold">Change password</h2>
      <form onSubmit={submit} className="flex flex-col gap-3">
        <Field label="Current password" type="password" autoComplete="current-password" required value={f.current} onChange={(e) => setF({ ...f, current: e.target.value })} />
        <Field label="New password" type="password" autoComplete="new-password" required value={f.next} onChange={(e) => setF({ ...f, next: e.target.value })} />
        <Field label="Repeat new password" type="password" autoComplete="new-password" required value={f.again} onChange={(e) => setF({ ...f, again: e.target.value })} />
        {error && <ErrorBox>{error}</ErrorBox>}
        <div><Button variant="primary" type="submit" busy={busy}>Change password</Button></div>
      </form>
    </Card>
  );
}

/** Everyone's phone: where texts and forgot-password codes go. Needs the current password for that reason. */
function Phone({ current, onSaved }: { current: string | null; onSaved: (phone: string) => void }) {
  const toast = useToast();
  const [f, setF] = useState({ phone: "", password: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ phone: string }>("/api/me/phone", { body: f });
      onSaved(r.phone);
      setF({ phone: "", password: "" });
      toast("Phone saved");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="p-5">
      <h2 className="mb-1 text-base font-bold">Phone</h2>
      <p className="mb-3 text-sm text-muted">{current ? <>Texts and reset codes go to <b className="text-ink">{showPhone(current)}</b>.</> : "No phone on your account yet."}</p>
      <form onSubmit={submit} className="flex flex-col gap-3">
        <Field label="New phone" type="tel" inputMode="tel" autoComplete="tel-national" placeholder="806 555 0101" required
          value={f.phone} onChange={(e) => { setF({ ...f, phone: e.target.value }); setError(null); }} />
        <Field label="Current password" type="password" autoComplete="current-password" required
          value={f.password} onChange={(e) => { setF({ ...f, password: e.target.value }); setError(null); }} />
        {error && <ErrorBox>{error}</ErrorBox>}
        <div><Button variant="primary" type="submit" busy={busy} disabled={!f.phone.trim() || !f.password}>Save phone</Button></div>
      </form>
    </Card>
  );
}

type Gap = { auto_fill: boolean; notice_hours: number; allow_pickups: boolean };
const MODES = [
  { auto: false, label: "Manual", hint: "You decide when to text free students" },
  { auto: true, label: "Automatic", hint: "Texts free students as soon as someone can't make it" },
];

function Gaps() {
  const toast = useToast();
  const { data, error: loadError } = useApi<Gap>("/api/settings");
  const [edit, setEdit] = useState<Gap | null>(null); // null until changed: the form shows what's saved
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const v = edit ?? data;

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!v) return;
    setBusy(true);
    setError(null);
    try {
      await api("/api/settings", { method: "PUT", body: v });
      toast("Settings saved");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="p-5">
      <h2 className="mb-3 text-base font-bold">Gaps</h2>
      {loadError && <ErrorBox>{loadError}</ErrorBox>}
      {v && (
        <form onSubmit={save} className="flex flex-col gap-4">
          <div className="flex flex-col gap-2">
            {MODES.map((m) => (
              <label key={m.label} className="flex cursor-pointer items-start gap-2.5">
                <input type="radio" name="mode" className="mt-1 accent-brand" checked={v.auto_fill === m.auto} onChange={() => setEdit({ ...v, auto_fill: m.auto })} />
                <span><span className="block text-sm font-semibold">{m.label}</span><span className="block text-xs text-muted">{m.hint}</span></span>
              </label>
            ))}
          </div>
          <Field label="Can't-make-it notice (hours)" type="number" min={0} max={72} required value={v.notice_hours}
            onChange={(e) => setEdit({ ...v, notice_hours: Number(e.target.value) })}
            hint="Students can drop a shift up to this many hours before it starts. 0 = any time before it starts." />
          <label className="flex cursor-pointer items-start gap-2.5">
            <input type="checkbox" className="mt-1 accent-brand" checked={v.allow_pickups} onChange={(e) => setEdit({ ...v, allow_pickups: e.target.checked })} />
            <span><span className="block text-sm font-semibold">Let students pick up slots that don&apos;t have enough people</span>
              <span className="block text-xs text-muted">&quot;Enough&quot; is the number per slot in Draft rules. Off: only you fill gaps.</span></span>
          </label>
          {error && <ErrorBox>{error}</ErrorBox>}
          <div><Button variant="primary" type="submit" busy={busy}>Save</Button></div>
        </form>
      )}
    </Card>
  );
}
