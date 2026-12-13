"use client";

/** Side drawer (bottom sheet on phones) for the selected bus. */

import { Gauge, MapPin, OctagonPause, Route as RouteIcon, Users, X } from "lucide-react";
import { useEffect } from "react";

import { Badge, Button, Skeleton } from "@/components/ui";
import { useRoute, useWhatIf, type Vehicle } from "@/lib/api";
import { delayColor, formatDelay, formatIST, formatOccupancy, rgbCss } from "@/lib/format";

export function BusDrawer({
  vehicle,
  onClose,
  onShowRoute,
  routeShown,
  whatIfEnabled,
}: {
  vehicle: Vehicle;
  onClose: () => void;
  onShowRoute: (routeId: string) => void;
  routeShown: boolean;
  whatIfEnabled: boolean;
}) {
  const { data: route, isLoading } = useRoute(vehicle.route_id);
  const whatIf = useWhatIf();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const direction = route?.directions.find((d) => d.direction_id === vehicle.direction_id);
  const nextStop = direction?.stops.find((s) => s.stop_sequence === vehicle.current_stop_sequence);
  const lastStop = direction?.stops.at(-1);
  const color = delayColor(vehicle.schedule_deviation_s);
  const stopped = (vehicle.speed_kmph ?? 0) < 1;

  return (
    <aside
      aria-label={`Bus ${vehicle.vehicle_id}`}
      className="absolute inset-x-0 bottom-0 z-20 max-h-[60%] overflow-y-auto rounded-t-2xl border border-border bg-card shadow-2xl shadow-black/40 md:inset-x-auto md:bottom-auto md:right-3 md:top-16 md:max-h-[calc(100%-5rem)] md:w-80 md:rounded-2xl"
    >
      <div className="sticky top-0 flex items-start gap-3 border-b border-border bg-card px-4 py-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="font-mono text-lg font-semibold">{vehicle.route_short_name ?? "—"}</span>
            {vehicle.direction_id !== null && <Badge>dir {vehicle.direction_id}</Badge>}
          </div>
          <div className="truncate text-xs text-muted">
            {direction?.headsign ? `towards ${direction.headsign}` : (route?.route.route_long_name ?? " ")}
          </div>
        </div>
        <button type="button" aria-label="Close" onClick={onClose} className="text-subtle hover:text-fg">
          <X size={18} />
        </button>
      </div>

      <div className="space-y-4 px-4 py-4">
        <div className="flex items-center gap-3 rounded-xl border border-border bg-card-2 p-3">
          <span className="h-10 w-1.5 rounded-full" style={{ background: rgbCss(color) }} />
          <div>
            <div className="text-lg font-semibold" style={{ color: rgbCss(color) }}>
              {formatDelay(vehicle.schedule_deviation_s)}
            </div>
            <div className="text-xs text-muted">against the timetable</div>
          </div>
        </div>

        <div>
          <div className="mb-1 flex items-center gap-1.5 text-xs text-muted">
            <MapPin size={13} /> {vehicle.current_status === "STOPPED_AT" ? "At stop" : "Next stop"}
          </div>
          {isLoading ? (
            <Skeleton className="h-10 w-full" />
          ) : nextStop ? (
            <div>
              <div className="text-sm font-medium">{nextStop.stop_name}</div>
              {nextStop.stop_name_kn && (
                <div lang="kn" className="text-sm text-muted">
                  {nextStop.stop_name_kn}
                </div>
              )}
              {lastStop && lastStop.stop_id !== nextStop.stop_id && (
                <div className="mt-1 text-[11px] text-subtle">
                  stop {nextStop.stop_sequence} of {lastStop.stop_sequence}
                </div>
              )}
            </div>
          ) : (
            <div className="text-sm text-subtle">Unknown</div>
          )}
        </div>

        <dl className="grid grid-cols-2 gap-3 text-sm">
          <div className="rounded-lg border border-border p-2.5">
            <dt className="flex items-center gap-1 text-[11px] text-muted">
              <Gauge size={12} /> Speed
            </dt>
            <dd className="tabular font-mono">
              {vehicle.speed_kmph !== null ? `${vehicle.speed_kmph.toFixed(0)} km/h` : "–"}
            </dd>
          </div>
          <div className="rounded-lg border border-border p-2.5">
            <dt className="flex items-center gap-1 text-[11px] text-muted">
              <Users size={12} /> Occupancy
            </dt>
            <dd>{formatOccupancy(vehicle.occupancy_status)}</dd>
          </div>
          <div className="rounded-lg border border-border p-2.5">
            <dt className="text-[11px] text-muted">Bus</dt>
            <dd className="font-mono text-xs">{vehicle.vehicle_id}</dd>
          </div>
          <div className="rounded-lg border border-border p-2.5">
            <dt className="text-[11px] text-muted">Last report</dt>
            <dd className="tabular font-mono text-xs">{formatIST(vehicle.event_ts)}</dd>
          </div>
        </dl>

        <div className="flex flex-wrap gap-2">
          {vehicle.route_id && !routeShown && (
            <Button size="sm" onClick={() => onShowRoute(vehicle.route_id!)}>
              <RouteIcon size={13} /> Show route
            </Button>
          )}
          {whatIfEnabled && (
            <Button
              size="sm"
              variant="danger"
              disabled={whatIf.breakdown.isPending || stopped}
              onClick={() => whatIf.breakdown.mutate({ vehicle_id: vehicle.vehicle_id, duration_s: 900 })}
              title="Stall this bus for 15 simulated minutes"
            >
              <OctagonPause size={13} />
              {whatIf.breakdown.isSuccess ? "Breakdown sent" : "Simulate breakdown"}
            </Button>
          )}
        </div>
        {whatIf.breakdown.isError && (
          <p className="text-xs text-red">Could not send: {whatIf.breakdown.error.message}</p>
        )}
      </div>
    </aside>
  );
}
