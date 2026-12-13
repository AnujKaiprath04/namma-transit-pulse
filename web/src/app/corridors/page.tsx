import type { Metadata } from "next";

import { CorridorsClient } from "@/components/client-only";

export const metadata: Metadata = { title: "Corridors" };

export default function CorridorsPage() {
  return <CorridorsClient />;
}
