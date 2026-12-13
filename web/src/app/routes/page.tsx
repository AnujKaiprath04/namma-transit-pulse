import type { Metadata } from "next";

import { RouteHealthClient } from "@/components/client-only";

export const metadata: Metadata = { title: "Route Health" };

export default function RouteHealthPage() {
  return <RouteHealthClient />;
}
