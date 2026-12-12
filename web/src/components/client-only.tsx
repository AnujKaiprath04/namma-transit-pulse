"use client";

/**
 * Map pages load without server rendering: MapLibre and deck.gl touch `window` on import.
 * `next/dynamic` with `ssr: false` must be called from a Client Component, so the wrappers
 * live here and pages stay Server Components.
 */

import dynamic from "next/dynamic";

import { Skeleton } from "@/components/ui";

function MapSkeleton() {
  return <Skeleton className="absolute inset-0 rounded-none" />;
}

export const LiveMapClient = dynamic(() => import("@/components/live-map/live-map"), {
  ssr: false,
  loading: MapSkeleton,
});

function PageSkeleton() {
  return (
    <div className="space-y-4 p-4 md:p-6">
      <Skeleton className="h-8 w-56" />
      <Skeleton className="h-64 w-full" />
      <Skeleton className="h-64 w-full" />
    </div>
  );
}

export const CorridorsClient = dynamic(() => import("@/components/corridors/corridors-view"), {
  ssr: false,
  loading: PageSkeleton,
});

export const RouteHealthClient = dynamic(() => import("@/components/routes/route-health-view"), {
  ssr: false,
  loading: PageSkeleton,
});

export const NetworkClient = dynamic(() => import("@/components/network/network-view"), {
  ssr: false,
  loading: PageSkeleton,
});

export const AlertsClient = dynamic(() => import("@/components/alerts/alerts-view"), {
  ssr: false,
  loading: PageSkeleton,
});

export const PipelineClient = dynamic(() => import("@/components/pipeline/pipeline-view"), {
  ssr: false,
  loading: PageSkeleton,
});
