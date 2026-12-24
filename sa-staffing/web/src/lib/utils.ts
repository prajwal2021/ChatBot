import { clsx, type ClassValue } from "clsx";

export const cn = (...a: ClassValue[]) => clsx(a);

/** "2026-12-14" → "Wk of Dec 14". In UTC, so the day can't shift with the browser's time zone. */
export const weekLabel = (monday: string) =>
  `Wk of ${new Date(`${monday}T00:00:00Z`).toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" })}`;

/** "8065550101" → "(806) 555-0101". */
export const showPhone = (p: string) => `(${p.slice(0, 3)}) ${p.slice(3, 6)}-${p.slice(6)}`;

/** "Maria Lopez" → "ML", for the round name badges. */
export const initials = (name: string) => name.split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();
