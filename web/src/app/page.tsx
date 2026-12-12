import type { Metadata } from "next";

import { LiveMapClient } from "@/components/client-only";

export const metadata: Metadata = { title: "Live Map" };

export default function LiveMapPage() {
  return <LiveMapClient />;
}
