import type { Metadata } from "next";

import { PipelineClient } from "@/components/client-only";

export const metadata: Metadata = { title: "Pipeline" };

export default function PipelinePage() {
  return <PipelineClient />;
}
