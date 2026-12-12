/** How each alert type looks and reads, shared by toasts, the feed and the map pulses. */

import { Gauge, OctagonPause, Rows3 } from "lucide-react";
import type { ReactNode } from "react";

import type { Alert, AlertType } from "@/lib/api";
import { COLORS, type RGB } from "@/lib/format";

export const ALERT_META: Record<AlertType, { label: string; color: RGB; tone: "warn" | "bad" | "info"; icon: ReactNode }> = {
  bunching: { label: "Bunching", color: COLORS.amber, tone: "warn", icon: <Rows3 size={14} /> },
  stall: { label: "Stall", color: COLORS.red, tone: "bad", icon: <OctagonPause size={14} /> },
  congestion: { label: "Congestion", color: COLORS.blue, tone: "info", icon: <Gauge size={14} /> },
};

function num(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

/** One-line human description of an alert from its details JSON. */
export function describeAlert(a: Alert): string {
  const d = a.details as Record<string, unknown>;
  const route = a.route_short_name ?? (typeof d.route_short_name === "string" ? d.route_short_name : null);
  if (a.alert_type === "bunching") {
    const gap = num(d.gap_m);
    return `${route ?? "Route"}: ${a.vehicle_ids?.length ?? 2} buses ${gap !== null ? `${Math.round(gap)} m apart` : "bunched"}`;
  }
  if (a.alert_type === "stall") {
    const s = num(d.stalled_for_s);
    const bus = a.vehicle_ids?.[0];
    return `${bus ?? "Bus"}${route ? ` on ${route}` : ""} stopped${s !== null ? ` for ${Math.round(s / 60)} min` : ""}`;
  }
  const speed = num(d.avg_speed_kmph);
  const buses = num(d.vehicles);
  return `Traffic at ${speed !== null ? `${speed.toFixed(1)} km/h` : "a crawl"}${buses !== null ? ` across ${buses} buses` : ""}`;
}
