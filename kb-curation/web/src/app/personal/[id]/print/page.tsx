"use client";
import { Printer } from "lucide-react";
import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useEffect } from "react";
import { useApi } from "@/lib/api";
import { ErrorNote, Loading } from "@/components/ui";
import { ChatDocument, type DocMsg } from "../../studio";

/** A chat as a clean document, and the browser's print dialog (Save as PDF) as soon as it's on screen. */
export default function PrintChat() {
  return <Suspense fallback={<Loading />}><Inner /></Suspense>;
}

function Inner() {
  const { id } = useParams<{ id: string }>();
  const chat = useSearchParams().get("chat");
  const project = useApi<{ name: string }>(`/api/personal/projects/${id}`);
  const q = useApi<{ title: string; by: string; messages: DocMsg[] }>(chat ? `/api/personal/projects/${id}/chats/${chat}` : null);
  const ready = !!(q.data && project.data);
  useEffect(() => { if (ready) { const t = setTimeout(() => window.print(), 400); return () => clearTimeout(t); } }, [ready]);
  return (
    <div className="scroll-thin h-full overflow-y-auto bg-white px-6 py-10 print:overflow-visible print:p-0">
      {q.error && !q.data ? <ErrorNote>{q.error}</ErrorNote> : !ready ? <Loading /> : (
        <>
          <div className="mx-auto mb-6 flex max-w-[46rem] justify-end print:hidden">
            <button onClick={() => window.print()} className="flex items-center gap-1.5 rounded-lg border border-line px-3 py-1.5 text-[13px] font-medium hover:bg-subtle"><Printer className="size-3.5" /> Print or save as PDF</button>
          </div>
          <ChatDocument printing title={q.data!.title} subtitle={`${project.data!.name} · Personal KB · ${q.data!.by} · ${new Date().toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" })}`} msgs={q.data!.messages} />
        </>
      )}
    </div>
  );
}
