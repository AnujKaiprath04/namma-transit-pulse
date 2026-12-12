import type { Metadata } from "next";

import { AlertsClient } from "@/components/client-only";

export const metadata: Metadata = { title: "Alerts" };

export default function AlertsPage() {
  return <AlertsClient />;
}
