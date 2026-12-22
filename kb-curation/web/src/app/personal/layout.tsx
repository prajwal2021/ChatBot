import type { Metadata } from "next";
import { Shell } from "./shell";

// Personal KB is its own product: the browser tab carries its name, not KB Curation's
export const metadata: Metadata = { title: "Personal KB" };

export default function PersonalLayout({ children }: { children: React.ReactNode }) {
  return <Shell>{children}</Shell>;
}
