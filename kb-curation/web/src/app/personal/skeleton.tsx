"use client";
import { cn } from "@/lib/utils";

/* Grey shapes where content is about to appear, so a page doesn't jump when it loads. */

export function Bone({ className }: { className?: string }) {
  return <span aria-hidden className={cn("block animate-pulse rounded-md bg-neutral-200/80", className)} />;
}

/** The projects list while it loads. */
export function ProjectCardsSkeleton() {
  return (
    <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3" aria-busy="true" aria-label="Loading projects">
      {Array.from({ length: 3 }, (_, i) => (
        <div key={i} className="min-h-[150px] rounded-2xl border border-line bg-white p-5">
          <Bone className="h-4 w-2/5" /><Bone className="mt-3 h-3 w-4/5" /><Bone className="mt-2 h-3 w-3/5" />
          <div className="mt-8 flex gap-2"><Bone className="size-6 rounded-full" /><Bone className="h-3 w-24 self-center" /></div>
        </div>
      ))}
    </div>
  );
}

/** A project page while it loads: header, sources and chat. */
export function ProjectSkeleton() {
  return (
    <div className="flex h-full flex-col bg-subtle" aria-busy="true" aria-label="Loading the project">
      <div className="flex items-center gap-3 border-b border-line bg-white px-6 py-4"><Bone className="h-5 w-56" /><Bone className="ml-auto h-8 w-24" /></div>
      <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 p-4 md:grid-cols-[minmax(280px,340px)_minmax(0,1fr)]">
        <div className="hidden rounded-2xl border border-line bg-white p-4 md:block">
          <Bone className="h-4 w-20" /><Bone className="mt-4 h-9 w-full" />
          {Array.from({ length: 5 }, (_, i) => <div key={i} className="mt-4 flex gap-2.5"><Bone className="size-4" /><div className="flex-1"><Bone className="h-3.5 w-3/4" /><Bone className="mt-1.5 h-3 w-1/2" /></div></div>)}
        </div>
        <div className="rounded-2xl border border-line bg-white p-6">
          <div className="mx-auto max-w-2xl pt-6"><div className="flex gap-3.5"><Bone className="size-12 rounded-2xl" /><div className="flex-1"><Bone className="h-6 w-1/2" /><Bone className="mt-2 h-3.5 w-2/3" /></div></div>
            <Bone className="mt-8 h-20 w-full rounded-2xl" /><div className="mt-6 grid grid-cols-2 gap-2"><Bone className="h-14" /><Bone className="h-14" /><Bone className="h-14" /><Bone className="h-14" /></div></div>
        </div>
      </div>
    </div>
  );
}
