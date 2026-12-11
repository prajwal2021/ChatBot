"use client";
import { Globe, Lock, Plus, Search, Users } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Suspense, useState, type ReactNode } from "react";
import { api, useApi } from "@/lib/api";
import { useUrlState } from "@/lib/url-state";
import { ago, cn } from "@/lib/utils";
import { Avatar, Badge, Button, ErrorNote, inputCls, Label, Loading, Modal, Tabs, ToastProvider, useToast } from "@/components/ui";
import { Bar, PK_OFF, TEAM_NOTE, type Me } from "./bar";
import { TeamPicker, type Member, type Project } from "./team";

/* Personal KB: the projects you own or are in, and the public ones others shared (Other KBs). */

type Tab = "mine" | "other";

export default function ProjectsPage() {
  return <ToastProvider><Suspense fallback={<Loading />}><Projects /></Suspense></ToastProvider>;
}

function Projects() {
  const mine = useApi<{ projects: Project[]; can_create: boolean }>("/api/personal/projects");
  const other = useApi<Project[]>("/api/personal/public");
  const me = useApi<Me>("/api/me");
  const [tab, setTab] = useUrlState<Tab>("tab", "mine");
  const [find, setFind] = useState("");
  const [creating, setCreating] = useState(false);
  const canCreate = !!mine.data?.can_create;

  const q = find.trim().toLowerCase();
  const found = (other.data ?? []).filter((p) => !q || `${p.name} ${p.owner.name}`.toLowerCase().includes(q));
  return (
    <div className="flex h-full flex-col overflow-y-auto bg-subtle">
      <Bar me={me.data} />
      {mine.error === PK_OFF ? <p className="mx-auto mt-16 max-w-md px-6 text-center text-sm text-muted">{PK_OFF} Ask an admin if you need it.</p> : (
      <main className="mx-auto w-full max-w-6xl px-7 py-6">
        <div className="flex items-start gap-4">
          <div>
            <h1 className="text-xl font-semibold tracking-tight">Personal KB</h1>
            <p className="mt-0.5 text-[13px] text-muted">Your projects, and public ones others shared.</p>
          </div>
          <div className="ml-auto flex items-center gap-2">
            {me.data?.team_role && <Link href="/personal/team" className="inline-flex h-9 items-center gap-1.5 rounded-[10px] border border-line bg-white px-3 text-[13px] font-medium hover:border-neutral-300"><Users className="size-4" /> Team KB</Link>}
            {canCreate && <Button variant="primary" onClick={() => setCreating(true)}><Plus className="size-4" /> New project</Button>}
          </div>
        </div>
        <Tabs className="mb-4 mt-5" value={tab} onChange={setTab}
          items={[{ value: "mine", label: "Your projects", count: mine.data?.projects.length }, { value: "other", label: "Other KBs", count: other.data?.length }]} />
        {me.data?.team_role && tab === "mine" && <p className="-mt-1 mb-4 flex items-center gap-1.5 text-xs text-muted"><Users className="size-3.5" /> {TEAM_NOTE}</p>}

        {tab === "mine" ? (
          mine.error && !mine.data ? <ErrorNote>{mine.error}</ErrorNote> : !mine.data ? <Loading /> : (
            !mine.data.projects.length && !canCreate ? (
              <p className="rounded-2xl border border-dashed border-neutral-300 px-6 py-12 text-center text-sm text-muted">You&apos;re not in any project yet. Ask a project owner to add you.</p>
            ) : (
              <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
                {mine.data.projects.map((p) => <MineCard key={p.id} p={p} />)}
                {canCreate && (
                  <button onClick={() => setCreating(true)} className="flex min-h-[150px] flex-col items-center justify-center gap-1 rounded-2xl border border-dashed border-neutral-300 bg-white/60 text-muted hover:border-neutral-400 hover:text-ink">
                    <Plus className="size-5" /><span className="text-[13px] font-medium">New project</span><span className="text-xs">Just you, or a team</span>
                  </button>
                )}
              </div>
            )
          )
        ) : (
          <>
            <div className="mb-3.5 flex flex-wrap items-center gap-3">
              <div className="relative w-72">
                <Search className="pointer-events-none absolute left-3 top-1/2 size-3.5 -translate-y-1/2 text-neutral-400" />
                <input className={cn(inputCls, "pl-8")} value={find} onChange={(e) => setFind(e.target.value)} placeholder="Search public KBs" aria-label="Search public KBs" />
              </div>
              <span className="ml-auto text-xs text-muted">Shared by their owners. You can read and ask, not change.</span>
            </div>
            {other.error && !other.data ? <ErrorNote>{other.error}</ErrorNote> : !other.data ? <Loading /> : !found.length ? (
              <p className="rounded-2xl border border-dashed border-neutral-300 px-6 py-12 text-center text-sm text-muted">{q ? "No public KB matches." : "No one has made a KB public yet."}</p>
            ) : (
              <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
                {found.map((p) => (
                  <Card key={p.id} p={p}>
                    {p.description && <p className="line-clamp-2 text-[13px] text-muted">{p.description}</p>}
                    <Foot>Owner: {p.owner.id === me.data?.id ? "You" : p.owner.name} · {files(p.files)}<span className="ml-auto">Updated {ago(p.updated_at)}</span></Foot>
                  </Card>
                ))}
              </div>
            )}
          </>
        )}
      </main>
      )}
      {creating && <NewProject onClose={() => setCreating(false)} />}
    </div>
  );
}

const files = (n: number) => `${n} ${n === 1 ? "file" : "files"}`;

function Card({ p, children }: { p: Project; children: ReactNode }) {
  return (
    <Link href={`/personal/${p.id}`} className="flex min-h-[150px] flex-col gap-1.5 rounded-2xl border border-line bg-white p-4 hover:border-neutral-300">
      <div className="flex items-start gap-2">
        <span className="min-w-0 flex-1 text-[15px] font-semibold leading-snug">{p.name}</span>
        {p.role === "owner" ? <span className="inline-flex h-[22px] items-center rounded-full bg-brand-soft px-2 text-xs font-medium text-brand">You own</span>
          : p.role === "member" ? <Badge>Member</Badge> : <Badge tone="blue">Public</Badge>}
      </div>
      {children}
    </Link>
  );
}

const Foot = ({ children }: { children: ReactNode }) => (
  <div className="mt-auto flex items-center gap-2 border-t border-line pt-2.5 text-xs text-muted">{children}</div>
);

function MineCard({ p }: { p: Project }) {
  const solo = p.members === 1;
  return (
    <Card p={p}>
      <p className="line-clamp-2 text-[13px] text-muted">{p.role === "owner" ? p.description || (solo ? "Just for you." : "") : `Owner: ${p.owner.name}`}</p>
      <Foot>
        {solo ? <><Lock className="size-3" /> Just you · {files(p.files)}</> : (
          <>
            <span className="flex">{(p.people ?? []).slice(0, 5).map((x, i) => <Avatar key={x.id} id={x.id} name={x.name} className={cn("size-6 border-2 border-white text-[10px]", i > 0 && "-ml-1.5")} />)}</span>
            {p.members} people · {files(p.files)}
          </>
        )}
        <span className="ml-auto flex items-center gap-2">
          {p.is_public && <Badge tone="blue">Public</Badge>}
          {p.role === "member" && <span>You: {p.can_upload ? "Add files" : "Ask only"}</span>}
        </span>
      </Foot>
    </Card>
  );
}

/** Name → team (or nobody) → who can find it. Creating takes you into the project. */
function NewProject({ onClose }: { onClose: () => void }) {
  const router = useRouter();
  const toast = useToast();
  const people = useApi<{ id: number; name: string }[]>("/api/personal/people");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [team, setTeam] = useState<Member[]>([]);
  const [isPublic, setIsPublic] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const create = async () => {
    setBusy(true);
    setErr("");
    try {
      const p = await api<Project>("/api/personal/projects", { body: { name, description, is_public: isPublic,
        members: team.map(({ user_id, can_upload, can_see_chats }) => ({ user_id, can_upload, can_see_chats })) } });
      toast(`${p.name} created.`);
      router.push(`/personal/${p.id}`);
    } catch (e) { setErr((e as Error).message); setBusy(false); }
  };
  const choice = (on: boolean) => cn("rounded-xl border p-3 text-left text-xs text-muted", on ? "border-ink ring-1 ring-ink" : "border-line hover:border-neutral-300");
  return (
    <Modal title="New project" width="max-w-xl" onClose={onClose}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} disabled={!name.trim()} onClick={create}>Create project</Button></>}>
      <Label>Name</Label>
      <input autoFocus className={inputCls} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Capstone Robot" />
      <div className="h-4" />
      <Label>Description <span className="font-normal text-muted">· optional</span></Label>
      <input className={inputCls} value={description} onChange={(e) => setDescription(e.target.value)} placeholder="What it's about, in a line" />
      <div className="h-4" />
      <Label>Team <span className="font-normal text-muted">· leave empty for a project just for you</span></Label>
      {people.error ? <ErrorNote>{people.error}</ErrorNote> : <TeamPicker value={team} onChange={setTeam} people={people.data ?? []} />}
      <p className="mt-1.5 text-xs text-muted">Everyone you add can read the files and ask questions. Their chats are their own unless they have <b>See team chats</b>.</p>
      <div className="h-4" />
      <Label>Who can find it</Label>
      <div className="grid grid-cols-2 gap-2" role="radiogroup" aria-label="Who can find it">
        <button type="button" role="radio" aria-checked={!isPublic} className={choice(!isPublic)} onClick={() => setIsPublic(false)}>
          <span className="mb-0.5 flex items-center gap-1.5 text-[13px] font-semibold text-ink"><Lock className="size-3.5" /> Team only</span>Just you and the people above.
        </button>
        <button type="button" role="radio" aria-checked={isPublic} className={choice(isPublic)} onClick={() => setIsPublic(true)}>
          <span className="mb-0.5 flex items-center gap-1.5 text-[13px] font-semibold text-ink"><Globe className="size-3.5" /> Public</span>Anyone signed in can read and ask, in Other KBs.
        </button>
      </div>
      {err && <p className="mt-3 text-sm text-orange-600">{err}</p>}
    </Modal>
  );
}
