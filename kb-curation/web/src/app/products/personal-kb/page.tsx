"use client";
import { ArrowRight, AtSign, BookOpenCheck, Check, CornerDownRight, FileText, Globe, Link2, Lock, MessageSquareQuote, ScanText, Search,
  Share2, ShieldCheck, Sparkles, Star, Users, Wand2 } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";

/* Personal KB, as a product: what it is and what it does, for anyone (no sign-in), from the products page. */

const FEATURES = [
  { icon: MessageSquareQuote, title: "Answers you can check", text: "Every fact is cited. Hover a number to see the passage; click it to open the source with that passage highlighted." },
  { icon: Sparkles, title: "Asks before it guesses", text: "When a request is unclear it asks one question with answers to click, then gets on with it." },
  { icon: FileText, title: "Every kind of source", text: "PDFs, Word, PowerPoint, Excel, notes, web pages and Google Docs by link, and scans and pictures read with OCR." },
  { icon: Wand2, title: "Studio", text: "Turn your sources into a briefing, an FAQ, a study guide, a timeline or a comparison, saved as a note you can edit." },
  { icon: Link2, title: "Open in Claude", text: "Carry any chat on in claude.ai or Claude Code, with its sources and citations, and have it saved back." },
  { icon: Share2, title: "Share and export", text: "A read-only link for colleagues, or the chat as a Word document, Markdown or a PDF." },
  { icon: Search, title: "Find anything", text: "⌘K searches your projects, every chat (even what was said) and the text of your sources." },
  { icon: Users, title: "Alone or with a team", text: "Private projects, or shared ones where each person's chats stay theirs unless you say otherwise." },
];

function Preview() {
  return (
    <div className="relative mx-auto w-full max-w-xl rounded-2xl border border-white/10 bg-white p-5 text-left text-ink shadow-[0_30px_80px_-30px_rgba(0,0,0,0.6)]">
      <div className="mb-4 flex items-center gap-2 text-[12px] text-muted"><Lock className="size-3.5" /> Course Ops Handbook · 6 sources</div>
      <p className="ml-auto w-fit max-w-[80%] rounded-2xl bg-neutral-100 px-3.5 py-2 text-[13.5px]">What changed in the late work policy?</p>
      <p className="mt-4 flex items-center gap-1.5 text-[12px] text-neutral-400"><Sparkles className="size-3.5" /> Searched twice · read 2 sources</p>
      <h3 className="mt-2 text-[15px] font-semibold">What changed in 2025</h3>
      <ul className="mt-1.5 list-disc space-y-1 pl-5 text-[13.5px] leading-relaxed text-neutral-700 marker:text-neutral-400">
        <li>Work can now be up to <b>72 hours</b> late, up from 48 <Chip n={1} /><Chip n={2} /></li>
        <li>The penalty is <b>10% per 24 hours</b> <Chip n={1} /></li>
        <li>Extensions are capped at <b>7 days</b> and must be asked for a day ahead <Chip n={1} /></li>
      </ul>
      <div className="mt-3 flex flex-wrap gap-1.5 text-[11.5px]">
        {["Late work policy 2025", "Late work policy 2023"].map((t, i) => (
          <span key={t} className="flex items-center gap-1.5 rounded-lg border border-line px-2 py-1"><FileText className="size-3 text-blue-600" />{t}<span className="text-neutral-400">{i + 1}</span></span>
        ))}
      </div>
      <div className="mt-3 overflow-hidden rounded-xl border border-line text-[12.5px]">
        {["Does this apply to quizzes?", "Draft an email to students about it"].map((f) => (
          <p key={f} className="flex items-center gap-2 border-b border-line px-3 py-2 last:border-b-0 text-neutral-600"><CornerDownRight className="size-3.5 text-neutral-400" />{f}</p>
        ))}
      </div>
      <div className="mt-3 flex items-center gap-2 rounded-xl border border-line px-3 py-2 text-[12.5px] text-neutral-400"><AtSign className="size-3.5" /> Ask, or tell it what to do with these sources</div>
    </div>
  );
}

function Chip({ n }: { n: number }) {
  return <span className="mx-0.5 inline-flex h-4 min-w-4 items-center justify-center rounded border border-neutral-200 bg-neutral-50 px-1 align-[1px] text-[9.5px] font-semibold text-neutral-600">{n}</span>;
}

function Step({ n, title, children }: { n: number; title: string; children: ReactNode }) {
  return (
    <div className="flex gap-3.5">
      <span className="grid size-8 shrink-0 place-items-center rounded-full bg-ink text-[13px] font-semibold text-white">{n}</span>
      <div><p className="text-[15px] font-semibold">{title}</p><p className="mt-1 text-[13.5px] leading-relaxed text-muted">{children}</p></div>
    </div>
  );
}

export default function PersonalKbProduct() {
  return (
    <div className="scroll-thin h-full overflow-y-auto bg-white text-ink">
      <header className="sticky top-0 z-30 border-b border-white/10 bg-[#161616]/95 text-white backdrop-blur">
        <div className="mx-auto flex h-14 max-w-6xl items-center gap-3 px-6">
          <Link href="/products" className="flex items-center gap-2.5">
            <div className="flex size-7 items-center justify-center rounded-lg bg-brand"><ShieldCheck className="size-4" /></div>
            <span className="text-[15px] font-semibold tracking-tight">TTU Online <span className="font-normal text-neutral-400">AI Platform</span></span>
          </Link>
          <span className="ml-auto" />
          <Link href="/products" className="text-[13px] text-neutral-300 hover:text-white">All products</Link>
          <Link href="/personal" className="flex h-8 items-center gap-1.5 rounded-lg bg-white px-3 text-[13px] font-medium text-ink hover:bg-neutral-200">Open Personal KB <ArrowRight className="size-3.5" /></Link>
        </div>
      </header>

      <section className="relative overflow-hidden bg-[#161616] text-white">
        <div aria-hidden className="pointer-events-none absolute -right-40 -top-40 size-[520px] rounded-full bg-brand/25 blur-3xl" />
        <div className="relative mx-auto grid max-w-6xl items-center gap-12 px-6 pb-20 pt-16 lg:grid-cols-[1fr_1.05fr]">
          <div>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-white/15 bg-white/5 px-3 py-1 text-xs text-neutral-300"><BookOpenCheck className="size-3" /> Personal KB</span>
            <h1 className="mt-5 text-[38px] font-semibold leading-[1.08] tracking-tight sm:text-[50px]">Your own assistant, grounded in your files.</h1>
            <p className="mt-4 max-w-xl text-[16px] leading-relaxed text-white/60">Put your documents, notes, web pages and scans in one place. Ask anything and get answers laid out like Claude&apos;s, with every fact tied to the exact passage it came from.</p>
            <div className="mt-8 flex flex-wrap gap-3">
              <Link href="/personal" className="inline-flex h-11 items-center gap-2 rounded-xl bg-brand px-5 text-sm font-medium hover:bg-brand-dark">Open Personal KB <ArrowRight className="size-4" /></Link>
              <a href="#features" className="inline-flex h-11 items-center rounded-xl border border-white/15 px-5 text-sm font-medium text-white/80 hover:bg-white/5">See what it does</a>
            </div>
            <ul className="mt-8 space-y-2 text-[13.5px] text-white/70">
              {["Private by default: projects are yours, or your team's", "Runs on Claude, with your project's own instructions", "Works in claude.ai and Claude Code too"].map((x) => (
                <li key={x} className="flex items-center gap-2"><Check className="size-4 text-emerald-400" />{x}</li>
              ))}
            </ul>
          </div>
          <Preview />
        </div>
      </section>

      <main id="features" className="mx-auto max-w-6xl scroll-mt-16 px-6 py-20">
        <h2 className="text-[28px] font-semibold tracking-tight">Everything a knowledge base should be</h2>
        <p className="mt-2 max-w-2xl text-[15px] text-muted">Built for the way people at TTU Online actually work: policies that change every year, course materials, meeting notes, and questions that need an answer you can trust.</p>
        <div className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {FEATURES.map((f) => (
            <div key={f.title} className="rounded-2xl border border-line p-5 transition-shadow hover:shadow-[0_10px_30px_-14px_rgba(0,0,0,0.18)]">
              <span className="grid size-9 place-items-center rounded-xl bg-subtle"><f.icon className="size-4.5" /></span>
              <h3 className="mt-3.5 text-[15px] font-semibold">{f.title}</h3>
              <p className="mt-1.5 text-[13.5px] leading-relaxed text-muted">{f.text}</p>
            </div>
          ))}
        </div>

        <section className="mt-20 grid gap-10 rounded-3xl bg-subtle p-8 sm:p-12 lg:grid-cols-[1fr_1.3fr]">
          <div>
            <h2 className="text-[24px] font-semibold tracking-tight">Up and running in a minute</h2>
            <p className="mt-2 text-[14px] text-muted">No setup beyond your account. Start from a template (course research, policy library, meeting notes, student support, research) or a blank project.</p>
          </div>
          <div className="space-y-6">
            <Step n={1} title="Make a project">Name it, pick a template if you like, and say how the assistant should answer: the tone, the format, what to focus on.</Step>
            <Step n={2} title="Add what you know">Upload files, paste links (they stay up to date), write notes, or drop in scans and photos of pages.</Step>
            <Step n={3} title="Ask, create, share">Ask in plain words, turn sources into a briefing or FAQ with Studio, and share or export what you find.</Step>
          </div>
        </section>

        <section className="mt-20 grid gap-6 lg:grid-cols-3">
          {[
            { icon: Lock, title: "Yours, privately", text: "A project is visible only to you and the people you add. Your chats are yours unless you share them." },
            { icon: Globe, title: "Current, on its own", text: "Links are read again every day, and answers say when two versions of a document disagree." },
            { icon: ScanText, title: "Honest about what it read", text: "It says when your sources don't cover something, and marks text that came from scans so you can check it." },
          ].map((x) => (
            <div key={x.title} className="flex gap-3.5">
              <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-ink text-white"><x.icon className="size-4" /></span>
              <div><p className="text-[15px] font-semibold">{x.title}</p><p className="mt-1 text-[13.5px] leading-relaxed text-muted">{x.text}</p></div>
            </div>
          ))}
        </section>

        <section className="mt-20 overflow-hidden rounded-3xl bg-[#161616] px-8 py-12 text-center text-white sm:px-12">
          <Star className="mx-auto size-5 text-amber-400" />
          <h2 className="mt-3 text-[26px] font-semibold tracking-tight">Ready when you are</h2>
          <p className="mx-auto mt-2 max-w-lg text-[14.5px] text-white/60">Sign in with your KB Curation account. If Personal KB isn&apos;t turned on for you yet, ask for access from the products page.</p>
          <div className="mt-6 flex justify-center gap-3">
            <Link href="/personal" className="inline-flex h-11 items-center gap-2 rounded-xl bg-brand px-5 text-sm font-medium hover:bg-brand-dark">Open Personal KB <ArrowRight className="size-4" /></Link>
            <Link href="/products" className="inline-flex h-11 items-center rounded-xl border border-white/15 px-5 text-sm font-medium text-white/80 hover:bg-white/5">All products</Link>
          </div>
        </section>
      </main>
      <footer className="border-t border-line">
        <div className="mx-auto max-w-6xl px-6 py-6 text-xs text-muted">Texas Tech University · TTU Online · Internal tools for authorized staff</div>
      </footer>
    </div>
  );
}
