"use client";
import { Plus, Search, Trash2 } from "lucide-react";
import { useState } from "react";
import { api, useApi } from "@/lib/api";
import { ROLE_HINT, ROLE_LABEL, type Role } from "@/lib/me";
import { cn } from "@/lib/utils";
import { useUrlState } from "@/lib/url-state";
import { Avatar, Badge, Button, Card, Drawer, ErrorNote, inputCls, Label, Loading, Page, PageHeader, Switch, useToast } from "@/components/ui";

type User = { id: number; name: string; email: string | null; role: Role; must_change_password: boolean; kb_view_only: boolean; agentscope: boolean; is_admin: boolean; kb_ids: number[]; cat_ids: number[]; personal_kb: boolean; pk_can_create: boolean; team_role: TeamRole | null; created_at: string };
type TeamRole = "member" | "manager";
type Bot = { id: number; key: string; name: string };
type Cat = { id: number; chatbot_id: number; parent_id: number | null; path: string; depth: number };
type Grant = { kb_ids: number[]; cat_ids: number[] };
type Filter = "all" | "admins" | "owners" | "curation" | "pk";
type Mode = "none" | "some" | "all";

/** Per knowledge base: None, Some categories (each brings its subcategories), or Everything (the id in kb_ids). */
function Access({ bots, cats, value, onChange }: { bots: Bot[]; cats: Cat[]; value: Grant; onChange: (g: Grant) => void }) {
  // "Some categories" with nothing ticked yet must stay open, so which KBs are on "Some" is kept here, not derived
  const [some, setSome] = useState<number[]>(() => bots.filter((b) => cats.some((c) => c.chatbot_id === b.id && value.cat_ids.includes(c.id))).map((b) => b.id));
  const toggle = (ids: number[], id: number, on: boolean) => (on ? [...ids, id] : ids.filter((x) => x !== id));
  const parentTicked = (c: Cat): boolean => {
    const parent = cats.find((p) => p.id === c.parent_id);
    return !!parent && (value.cat_ids.includes(parent.id) || parentTicked(parent));
  };
  // Ticking the last unticked subcategory ticks the parent instead (it covers them all), and so on up the tree
  const tick = (c: Cat, on: boolean) => {
    let ids = toggle(value.cat_ids, c.id, on);
    for (let p = cats.find((x) => x.id === c.parent_id); on && p; p = cats.find((x) => x.id === p!.parent_id)) {
      const kids = cats.filter((k) => k.parent_id === p!.id).map((k) => k.id);
      if (!kids.every((k) => ids.includes(k))) break;
      ids = [...ids.filter((x) => !kids.includes(x)), p.id];
    }
    onChange({ ...value, cat_ids: ids });
  };
  const mode = (b: Bot): Mode => (value.kb_ids.includes(b.id) ? "all" : some.includes(b.id) ? "some" : "none");
  const setMode = (b: Bot, m: Mode) => {
    const mine = new Set(cats.filter((c) => c.chatbot_id === b.id).map((c) => c.id));
    setSome(toggle(some.filter((x) => x !== b.id), b.id, m === "some"));
    onChange({ kb_ids: toggle(value.kb_ids.filter((x) => x !== b.id), b.id, m === "all"),
               cat_ids: m === "some" ? value.cat_ids : value.cat_ids.filter((x) => !mine.has(x)) });
  };
  return (
    <div className="space-y-2">
      {bots.map((b) => (
        <div key={b.id} className="overflow-hidden rounded-xl border border-line">
          <div className="flex items-center gap-3 bg-subtle px-3 py-2">
            <p className="min-w-0 flex-1 truncate text-[13px] font-semibold">{b.name}</p>
            <div className="inline-flex rounded-[9px] border border-line bg-white p-0.5" role="radiogroup" aria-label={`Access to ${b.name}`}>
              {(["none", "some", "all"] as const).map((m) => (
                <button key={m} type="button" role="radio" aria-checked={mode(b) === m} onClick={() => setMode(b, m)}
                  className={cn("rounded-[7px] px-2.5 py-1 text-xs font-medium", mode(b) === m ? "bg-ink text-white" : "text-muted hover:text-ink")}>
                  {{ none: "None", some: "Some categories", all: "Everything" }[m]}
                </button>
              ))}
            </div>
          </div>
          {mode(b) === "some" && (
            <div className="scroll-thin max-h-56 overflow-y-auto px-3 py-2">
              {cats.filter((c) => c.chatbot_id === b.id).map((c) => {
                const included = parentTicked(c);   // shown ticked and locked: access comes from above
                return (
                  <label key={c.id} className={cn("flex items-center gap-1.5 py-0.5 text-[13px]", included && "text-muted")} style={{ paddingLeft: c.depth * 16 }}>
                    <input type="checkbox" checked={included || value.cat_ids.includes(c.id)} disabled={included}
                      onChange={(e) => tick(c, e.target.checked)} />
                    {c.path.split(" > ").pop()}
                  </label>
                );
              })}
              {!cats.some((c) => c.chatbot_id === b.id) && <p className="py-1 text-xs text-muted">This knowledge base has no categories yet.</p>}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

/** What a user can open, in a few words, for the table. */
function summary(u: User, bots: Bot[], cats: Cat[]): string {
  if (u.is_admin) return "All knowledge bases";
  const parts = bots.flatMap((b) => {
    if (u.kb_ids.includes(b.id)) return [`${b.name}: everything`];
    const n = cats.filter((c) => c.chatbot_id === b.id && u.cat_ids.includes(c.id)).length;
    return n ? [`${b.name}: ${n} ${n === 1 ? "category" : "categories"}`] : [];
  });
  return parts.join(" · ") || "No access";
}

/* Replaced by Access (whole KB or some categories):
function KbBoxes({ bots, value, onChange }: { bots: Bot[]; value: number[]; onChange: (ids: number[]) => void }) {
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1">
      {bots.map((b) => (
        <label key={b.id} className="flex items-center gap-1.5 text-[13px]">
          <input type="checkbox" checked={value.includes(b.id)} onChange={(e) => onChange(e.target.checked ? [...value, b.id] : value.filter((x) => x !== b.id))} />
          {b.name}
        </label>
      ))}
    </div>
  );
}
*/

const curates = (u: User) => !u.is_admin && u.role !== "kb_owner" && (u.kb_ids.length > 0 || u.cat_ids.length > 0);
const pkOnly = (u: User) => !u.is_admin && u.role !== "kb_owner" && u.personal_kb && !curates(u);
const FILTERS: Record<Filter, (u: User) => boolean> = { all: () => true, admins: (u) => u.is_admin, owners: (u) => u.role === "kb_owner", curation: curates, pk: pkOnly };
const roleOf = (u: User | null): Role => (u?.is_admin ? "admin" : u?.role === "kb_owner" ? "kb_owner" : "member");

export default function UsersPage() {
  const toast = useToast();
  const { data: users, error, reload } = useApi<User[]>("/api/admin/users");
  const { data: bots } = useApi<Bot[]>("/api/chatbots");
  const { data: cats } = useApi<Cat[]>("/api/admin/categories");
  const { data: me } = useApi<{ id: number }>("/api/me");
  const [filter, setFilter] = useUrlState<Filter>("filter", "all");
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<User | "new" | null>(null);
  const [openId, setOpenId] = useUrlState<string>("open", "");   // ?open=<id>: from a "forgot their password" notice
  const drawer = open ?? users?.find((x) => String(x.id) === openId) ?? null;
  const close = () => { setOpen(null); if (openId) setOpenId(""); };

  const needle = q.trim().toLowerCase();
  const shown = (users ?? []).filter((u) => (FILTERS[filter] ?? FILTERS.all)(u) && (u.name.toLowerCase().includes(needle) || (u.email ?? "").includes(needle)));
  return (
    <Page>
      <PageHeader title="Users" description="Who can sign in and what they can open. Click a person to change anything."
        actions={<Button variant="primary" onClick={() => setOpen("new")}><Plus className="size-4" /> Add user</Button>} />
      {error && <ErrorNote>{error}</ErrorNote>}
      {!error && (!users || !bots || !cats) ? <Loading /> : users && bots && cats && (
        <>
          <div className="mb-4 flex flex-wrap items-center gap-2">
            <div className="relative w-64">
              <Search className="pointer-events-none absolute left-3 top-1/2 size-3.5 -translate-y-1/2 text-neutral-400" />
              <input className={cn(inputCls, "pl-8")} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a person" aria-label="Find a person" />
            </div>
            {(["all", "admins", "owners", "curation", "pk"] as const).map((f) => (
              <button key={f} type="button" onClick={() => setFilter(f)} aria-pressed={filter === f}
                className={cn("rounded-full border px-3 py-1 text-xs font-medium", filter === f ? "border-ink bg-ink text-white" : "border-line bg-white text-neutral-700 hover:bg-subtle")}>
                {{ all: "All", admins: "Admins", owners: "KB owners", curation: "Curation", pk: "Personal KB only" }[f]} · {users.filter(FILTERS[f]).length}
              </button>
            ))}
          </div>
          <Card className="overflow-hidden">
            <table className="w-full text-left text-[13px]">
              <thead className="border-b border-line bg-subtle text-xs text-muted">
                <tr><th className="w-[30%] py-2.5 pl-5 pr-3 font-medium">Person</th><th className="px-3 font-medium">Curation</th><th className="px-3 font-medium">Personal KB</th><th className="w-20" /></tr>
              </thead>
              <tbody className="divide-y divide-line">
                {shown.map((u) => (
                  <tr key={u.id} className="cursor-pointer hover:bg-subtle" onClick={() => setOpen(u)}>
                    <td className="py-2.5 pl-5 pr-3">
                      <div className="flex items-center gap-2.5">
                        <Avatar id={u.id} name={u.name} />
                        <span className="min-w-0">
                          <span className="block font-medium">{u.name}{u.id === me?.id && <span className="ml-1.5 text-xs font-normal text-muted">(you)</span>}
                            {u.must_change_password && <span title="Signs in with a password an admin set and must choose their own" className="ml-1.5 rounded-full bg-amber-50 px-1.5 py-px text-[11px] font-medium text-amber-700">New password due</span>}</span>
                          {u.email && <span className="block text-xs text-muted">{u.email}</span>}
                        </span>
                      </div>
                    </td>
                    <td className="px-3 py-2.5">
                      {u.is_admin ? <span className="inline-flex h-[22px] items-center rounded-full bg-brand-soft px-2 text-xs font-medium text-brand">Admin · everything</span>
                        : u.role === "kb_owner" ? <span className="flex flex-wrap items-center gap-1.5"><Badge tone="blue">KB owner</Badge>{bots.filter((b) => u.kb_ids.includes(b.id)).map((b) => b.name).join(" · ") || <span className="text-muted">No knowledge base yet</span>}</span>
                        : curates(u) ? <>{summary(u, bots, cats)}{u.kb_view_only && <Badge tone="outline" className="ml-2">View only</Badge>}</> : <span className="text-muted">—</span>}
                    </td>
                    <td className="px-3 py-2.5">
                      {u.is_admin || u.personal_kb
                        ? <Badge tone="blue">{u.is_admin || u.pk_can_create ? "Uses · Creates projects" : "Uses"}</Badge>
                        : <Badge tone="outline">No access</Badge>}
                      {pkOnly(u) && <span className="ml-2 text-xs text-muted">Personal KB only</span>}
                      {u.team_role && <span className="ml-2 text-xs text-muted">· Dev team{u.team_role === "manager" ? " (Manager)" : ""}</span>}
                    </td>
                    <td className="px-3 py-2.5 text-right">
                      <Button size="sm" onClick={(e) => { e.stopPropagation(); setOpen(u); }}>Edit</Button>
                    </td>
                  </tr>
                ))}
                {!shown.length && <tr><td colSpan={4} className="py-8 text-center text-muted">Nobody matches.</td></tr>}
              </tbody>
            </table>
          </Card>
        </>
      )}
      {drawer && bots && cats && (
        <UserDrawer key={drawer === "new" ? "new" : drawer.id} user={drawer === "new" ? null : drawer} self={drawer !== "new" && drawer.id === me?.id}
          bots={bots} cats={cats} onClose={close} onDone={(msg) => { close(); reload(); toast(msg); }} />
      )}
    </Page>
  );
}

/** One panel to add a user or change one: account, admin, curation access, Personal KB. Names can't change (History stores them). */
function UserDrawer({ user, self, bots, cats, onClose, onDone }: { user: User | null; self: boolean; bots: Bot[]; cats: Cat[]; onClose: () => void; onDone: (msg: string) => void }) {
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [newPw, setNewPw] = useState(false);
  const [email, setEmail] = useState(user?.email ?? "");
  const [role, setRole] = useState<Role>(roleOf(user));
  const isAdmin = role === "admin";
  const owner = role === "kb_owner";
  const [grant, setGrant] = useState<Grant>({ kb_ids: user?.kb_ids ?? [], cat_ids: user?.cat_ids ?? [] });
  const [pkUse, setPkUse] = useState(user?.personal_kb ?? true);
  const [pkCreate, setPkCreate] = useState(user?.pk_can_create ?? true);
  const [team, setTeam] = useState<TeamRole | null>(user?.team_role ?? null);   // null: not on the dev team
  const [viewOnly, setViewOnly] = useState(user?.kb_view_only ?? false);
  const [agentscope, setAgentscope] = useState(user?.agentscope ?? false);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const pwOk = password.length >= 8;
  const ready = user ? !newPw || pwOk : name.trim() !== "" && pwOk;
  const save = async () => {
    setBusy(true);
    setErr("");
    const body = { role, email: email.trim(), kb_view_only: role === "member" && viewOnly, agentscope, kb_ids: grant.kb_ids, cat_ids: owner ? [] : grant.cat_ids, personal_kb: pkUse, pk_can_create: pkCreate,
                   team_role: !owner && (isAdmin || pkUse) ? team : null };
    try {
      if (user) {
        await api(`/api/admin/users/${user.id}`, { method: "PATCH", body: newPw ? { ...body, password } : body });
        onDone(newPw ? `Saved. ${user.name} was signed out and chooses their own password at next sign-in.` : `Saved changes for ${user.name}.`);
      } else {
        const u = await api<User>("/api/admin/users", { body: { ...body, name, password } });
        onDone(`${u.name} added.`);
      }
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  const remove = async () => {
    if (!user || !confirm(`Delete ${user.name}?\n\nThey are signed out everywhere. Personal KB projects they own are deleted too.`)) return;
    setBusy(true);
    try { await api(`/api/admin/users/${user.id}`, { method: "DELETE" }); onDone(`${user.name} deleted.`); }
    catch (e) { setErr((e as Error).message); setBusy(false); }
  };

  const section = "border-b border-line py-5 first:pt-0 last:border-b-0";
  return (
    <Drawer onClose={onClose} title={user ? <span className="flex items-center gap-2.5"><Avatar id={user.id} name={user.name} className="size-7" />{user.name}</span> : "Add user"}
      subtitle={user ? `Added ${new Date(user.created_at).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" })}` : "New account"}>
      <div>
        <section className={section}>
          <h3 className="mb-3 text-[13px] font-semibold">Account</h3>
          {user ? (
            <>
              <Label>Name</Label>
              <p className="text-sm">{user.name} <span className="text-xs text-muted">· names can&apos;t change: History stores them</span></p>
              <div className="h-3" />
              <Label>Email <span className="font-normal text-muted">(they can sign in with it)</span></Label>
              <input type="email" className={inputCls} value={email} onChange={(e) => setEmail(e.target.value)} placeholder="name@ttu.edu" />
              {!self && (newPw ? (
                <div className="mt-4">
                  <Label>New password</Label>
                  <input autoFocus type="password" autoComplete="new-password" className={inputCls} value={password} onChange={(e) => setPassword(e.target.value)} placeholder="At least 8 characters" />
                  <p className="mt-1.5 text-xs text-muted">They&apos;re signed out everywhere, sign in with it once, then choose their own. <button type="button" className="font-medium text-ink underline" onClick={() => { setNewPw(false); setPassword(""); }}>Keep the old one</button></p>
                </div>
              ) : (
                <div className="mt-4 flex items-center gap-2">
                  <Button size="sm" onClick={() => setNewPw(true)}>Set a new password</Button>
                  <span className="text-xs text-muted">For a forgotten password.</span>
                </div>
              ))}
            </>
          ) : (
            <>
              <Label>Name</Label>
              <input autoFocus className={inputCls} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Jane Doe" />
              <div className="h-3" />
              <Label>Email <span className="font-normal text-muted">(optional; they can sign in with it)</span></Label>
              <input type="email" className={inputCls} value={email} onChange={(e) => setEmail(e.target.value)} placeholder="name@ttu.edu" />
              <div className="h-3" />
              <Label>Starting password</Label>
              <input type="password" autoComplete="new-password" className={inputCls} value={password} onChange={(e) => setPassword(e.target.value)} placeholder="At least 8 characters" />
              <p className="mt-1.5 text-xs text-muted">Give it to them. They choose their own the first time they sign in.</p>
            </>
          )}
        </section>

        <section className={section}>
          <h3 className="mb-3 text-[13px] font-semibold">Role</h3>
          <div role="radiogroup" aria-label="Role" className="grid gap-2 sm:grid-cols-3">
            {(["admin", "kb_owner", "member"] as const).map((r) => (
              <button key={r} type="button" role="radio" aria-checked={role === r} disabled={self && r !== "admin"} onClick={() => setRole(r)}
                className={cn("rounded-xl border p-3 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-50",
                  role === r ? "border-ink bg-subtle ring-1 ring-ink" : "border-line hover:border-neutral-400")}>
                <span className="block text-[13px] font-semibold">{ROLE_LABEL[r]}</span>
                <span className="mt-1 block text-xs leading-snug text-muted">{ROLE_HINT[r]}</span>
              </button>
            ))}
          </div>
          {self && <p className="mt-2 text-xs text-muted">You can&apos;t remove your own admin access.</p>}
        </section>

        {owner && (
          <section className={section}>
            <h3 className="text-[13px] font-semibold">Knowledge bases they own</h3>
            <p className="mb-3 text-xs text-muted">They see only these, whole, and run them end to end. Everything else stays hidden.</p>
            <div className="space-y-1.5">
              {bots.map((b) => (
                <label key={b.id} className="flex cursor-pointer items-center gap-2 rounded-lg border border-line px-3 py-2 text-[13px] hover:bg-subtle">
                  <input type="checkbox" className="accent-ink" checked={grant.kb_ids.includes(b.id)}
                    onChange={(e) => setGrant({ kb_ids: e.target.checked ? [...grant.kb_ids, b.id] : grant.kb_ids.filter((x) => x !== b.id), cat_ids: [] })} />
                  <span className="font-medium">{b.name}</span>
                </label>
              ))}
            </div>
          </section>
        )}

        {role === "member" && (
          <section className={section}>
            <h3 className="text-[13px] font-semibold">Curation</h3>
            <p className="mb-3 text-xs text-muted">Which knowledge bases they can review. Leave all on “None” for someone who only uses Personal KB.</p>
            <Access bots={bots} cats={cats} value={grant} onChange={setGrant} />
            <div className="mt-4">
              <Switch on={viewOnly} onChange={setViewOnly} label="View only"
                hint="They see these knowledge bases, releases included, but can't edit, approve, release or publish anything in them." />
            </div>
          </section>
        )}

        <section className={section}>
          <h3 className="mb-3 text-[13px] font-semibold">Personal KB</h3>
          <div className="space-y-3">
            <Switch on={isAdmin || pkUse} onChange={setPkUse} disabled={isAdmin} label="Can use Personal KB"
              hint="Join projects they're added to, ask questions, and browse Other KBs." />
            {(isAdmin || pkUse) && (
              <div className="ml-4 space-y-3 border-l-2 border-line pl-4">
                <Switch on={isAdmin || pkCreate} onChange={setPkCreate} disabled={isAdmin} label="Can create projects"
                  hint="Off: they only work in projects someone else adds them to." />
                {!owner && <Switch on={team !== null} onChange={(on) => setTeam(on ? "member" : null)} label="Part of the dev team"
                  hint="Opens Team KB. They can ask about the work of everyone on the dev team, private projects included, and the team can ask about theirs." />}
                {!owner && team && (
                  <div role="radiogroup" aria-label="Role" className="ml-4 border-l-2 border-line pl-4">
                    <p className="mb-1.5 text-[13px] font-medium">Role</p>
                    {([["member", "Team member"], ["manager", "Manager"]] as const).map(([v, label]) => (
                      <label key={v} className="flex cursor-pointer items-center gap-2 py-0.5 text-[13px]">
                        <input type="radio" name="team-role" className="accent-ink" checked={team === v} onChange={() => setTeam(v)} />{label}
                      </label>
                    ))}
                    <p className="mt-1 text-xs text-muted">A label for now: both roles see the same.</p>
                  </div>
                )}
              </div>
            )}
          </div>
          {isAdmin && <p className="mt-3 rounded-[10px] border border-blue-100 bg-blue-50 px-3 py-2 text-xs text-blue-800">Admins can always use Personal KB and create projects.</p>}
          {owner && <p className="mt-3 rounded-[10px] border border-blue-100 bg-blue-50 px-3 py-2 text-xs text-blue-800">KB owners never get Orbit, Worklog or Team KB, whatever these switches say.</p>}
        </section>

        {!isAdmin && (
          <section className={section}>
            <h3 className="mb-3 text-[13px] font-semibold">Other apps</h3>
            <Switch on={agentscope} onChange={setAgentscope} label="AgentScope"
              hint="Open the evaluation app that judges every chatbot and phone-agent answer. Admins always can." />
          </section>
        )}

        {err && <p className="mb-3 text-sm text-orange-600">{err}</p>}
        <div className="sticky bottom-0 -mx-6 -mb-5 flex items-center gap-2 border-t border-line bg-subtle px-6 py-3.5">
          {user && !self && <Button variant="danger" disabled={busy} onClick={remove}><Trash2 className="size-3.5" /> Delete user</Button>}
          <Button className="ml-auto" onClick={onClose}>Cancel</Button>
          <Button variant="primary" busy={busy} disabled={!ready} onClick={save}>{user ? "Save changes" : "Add user"}</Button>
        </div>
      </div>
    </Drawer>
  );
}

/* Replaced by UserDrawer (one panel for add and edit, with Personal KB switches and password reset):
function EditAccess({ user, bots, cats, onClose, onSave }: { user: User; bots: Bot[]; cats: Cat[]; onClose: () => void; onSave: (g: Grant) => Promise<void> }) {
  const [grant, setGrant] = useState<Grant>({ kb_ids: user.kb_ids, cat_ids: user.cat_ids });
  const [busy, setBusy] = useState(false);
  const save = async () => { setBusy(true); try { await onSave(grant); } finally { setBusy(false); } };
  return (
    <Modal title={`Access for ${user.name}`} width="max-w-lg" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} onClick={save}>Save</Button></>}>
      <Access bots={bots} cats={cats} value={grant} onChange={setGrant} />
    </Modal>
  );
}

function AddUser({ bots, cats, onClose, onDone }: { bots: Bot[]; cats: Cat[]; onClose: () => void; onDone: (name: string) => void }) {
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [grant, setGrant] = useState<Grant>({ kb_ids: [], cat_ids: [] });
  const [isAdmin, setIsAdmin] = useState(false);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      const u = await api<User>("/api/admin/users", { body: { name, password, is_admin: isAdmin, ...grant } });
      onDone(u.name);
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  return (
    <Modal title="Add user" width="max-w-lg" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} disabled={!name.trim() || password.length < 8} onClick={save}>Add user</Button></>}>
      <Label>Name</Label>
      <input autoFocus className={inputCls} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Jane Doe" />
      <div className="h-3" />
      <Label>Starting password</Label>
      <input type="password" autoComplete="new-password" className={inputCls} value={password} onChange={(e) => setPassword(e.target.value)} />
      <p className="mt-1.5 text-xs text-muted">At least 8 characters. Give it to them; they can change it in Settings.</p>
      <div className="h-4" />
      <label className="flex items-center gap-1.5 text-[13px] font-medium"><input type="checkbox" checked={isAdmin} onChange={(e) => setIsAdmin(e.target.checked)} /> Admin</label>
      {!isAdmin && <><div className="h-3" /><Label>Access</Label><Access bots={bots} cats={cats} value={grant} onChange={setGrant} /></>}
      {err && <p className="mt-3 text-sm text-orange-600">{err}</p>}
    </Modal>
  );
}
*/
