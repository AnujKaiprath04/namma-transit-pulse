import type { Metadata } from "next";

import { NetworkClient } from "@/components/client-only";

export const metadata: Metadata = { title: "Network" };

export default function NetworkPage() {
  return <NetworkClient />;
}
