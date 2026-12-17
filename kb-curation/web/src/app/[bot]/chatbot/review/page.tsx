"use client";
import { CheckCircle2, ChevronRight, ShieldCheck } from "lucide-react";
import Link from "next/link";
import { useApi } from "@/lib/api";
import { CB_KIND, type CbDraft, type CbEntry } from "@/lib/cb";
import { useBot } from "@/components/shell";
import { Badge, Button, Card, Empty, ErrorNote, Loading, Page, PageHeader } from "@/components/ui";
import { ago } from "@/lib/utils";

export default function ChatbotReviewPage() {
  const bot = useBot();
  const list = useApi<CbEntry[]>(`/api/chatbots/${bot}/chatbot/entries?view=review`, 30000);
  const draft = useApi<CbDraft>(`/api/chatbots/${bot}/chatbot/draft`);
  const unpublished = draft.data?.changes.length ?? 0;
  return (
    <Page>
      <PageHeader title="Chatbot review" description="Changes published in KB Curation that affect the chatbot KB. Nothing changes in the chatbot KB until you approve it here." />
      {list.error && <ErrorNote>{list.error}</ErrorNote>}
      {!list.data ? (!list.error && <Loading />) : list.data.length === 0 ? (
        <Card><Empty icon={<CheckCircle2 className="size-5" />} title="All caught up"
          action={unpublished > 0 ? <Link href={`/${bot}/chatbot/checks`}><Button variant="primary"><ShieldCheck className="size-4" /> Next: the release check ({unpublished} to publish)</Button></Link> : undefined}>
          {unpublished > 0 ? "Approved changes go out once the release check passes and the new version is published." : "When someone publishes or retires an article in KB Curation, the matching chatbot entry shows up here."}</Empty></Card>
      ) : (
        <Card className="divide-y divide-line">
          {list.data.map((e) => {
            const k = CB_KIND[e.kind ?? "update"];
            return (
              <Link key={e.id} href={`/${bot}/chatbot/entry/${e.id}`} className="flex items-center gap-3 px-5 py-3.5 hover:bg-subtle">
                <Badge tone={k.tone} className="w-[86px] justify-center">{k.label}</Badge>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-[13px] font-medium">{e.title}</p>
                  <p className="truncate text-xs text-muted">{e.category}{e.article?.number && ` · ${e.article.number}`} · {e.reason}</p>
                </div>
                <span className="shrink-0 text-xs text-muted">{ago(e.detected_at)}</span>
                <ChevronRight className="size-4 shrink-0 text-neutral-400" />
              </Link>
            );
          })}
        </Card>
      )}
    </Page>
  );
}
