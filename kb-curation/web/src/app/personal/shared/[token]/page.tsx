"use client";
import { Link2, Printer } from "lucide-react";
import { useParams } from "next/navigation";
import { useApi } from "@/lib/api";
import { ago } from "@/lib/utils";
import { ErrorNote, Loading } from "@/components/ui";
import { ChatDocument, type DocMsg } from "../../studio";

/** A chat someone shared by link: read-only, for anyone signed in. */
export default function SharedChat() {
  const { token } = useParams<{ token: string }>();
  const q = useApi<{ title: string; project: string; by: string; shared_at: string; mine: boolean; messages: DocMsg[] }>(`/api/personal/shared/${token}`);
  const d = q.data;
  return (
    <div className="scroll-thin h-full overflow-y-auto bg-white px-6 py-10 print:overflow-visible print:p-0">
      {q.error && !d ? <div className="mx-auto max-w-md pt-10"><ErrorNote>{q.error}</ErrorNote></div> : !d ? <Loading /> : (
        <>
          <div className="mx-auto mb-6 flex max-w-[46rem] items-center gap-2 rounded-xl border border-line bg-subtle px-3.5 py-2 text-[12.5px] text-muted print:hidden">
            <Link2 className="size-3.5 shrink-0" /> {d.mine ? "You shared this chat. Anyone signed in with the link can read it." : `Shared by ${d.by} ${ago(d.shared_at)}. Read-only.`}
            <button onClick={() => window.print()} className="ml-auto flex items-center gap-1 font-medium text-ink hover:underline"><Printer className="size-3.5" /> Print</button>
          </div>
          <ChatDocument title={d.title} subtitle={`${d.project} · Personal KB · ${d.by}`} msgs={d.messages} />
        </>
      )}
    </div>
  );
}
