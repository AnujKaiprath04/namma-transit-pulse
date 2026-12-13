"use client";

/**
 * Route Health: how regular one route is. Headways by hour, bunching events over time,
 * live delay distribution, and average delay at each stop along the route.
 */

import type { PickingInfo } from "@deck.gl/core";
import { PathLayer, ScatterplotLayer } from "@deck.gl/layers";
import { useQuery } from "@tanstack/react-query";
import { MapPin } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useMemo, useRef, useState } from "react";
import type { MapRef } from "react-map-gl/maplibre";

import { baseOption, Chart, CHART_COLORS, type ChartOption } from "@/components/chart";
import { BaseMap, escapeHtml, tooltip, type Tooltip } from "@/components/map/base-map";
import { bounds } from "@/components/map/fit";
import { useFocus, useTheme } from "@/components/providers";
import { RouteSearch } from "@/components/route-search";
import { Badge, Button, Card, EmptyState, ErrorState, PageHeader, Segmented, Skeleton, Stat } from "@/components/ui";
import {
  apiGet,
  useAlerts,
  useRoute,
  useRouteHeadways,
  useRouteVehicles,
  type Alert,
  type RouteDetail,
  type RouteHeadways,
  type RouteSummary,
  type Vehicle,
} from "@/lib/api";
import {
  COLORS,
  delayColor,
  formatDelay,
  formatIST,
  formatNumber,
  isOnTime,
  rgbCss,
} from "@/lib/format";

type HeadwayHour = RouteHeadways["hours"][number];
type StopDelay = RouteHeadways["stop_delays"][number];

function useBusiestRoute(enabled: boolean) {
  return useQuery({
    queryKey: ["routes", "busiest"],
    queryFn: ({ signal }) => apiGet<RouteSummary[]>("/routes", { limit: 1 }, signal),
    enabled,
    staleTime: Infinity,
  });
}

export default function RouteHealthView() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const fromUrl = params.get("route");
  // With no route in the URL, open the route that bunched most recently: it is being simulated,
  // so it has live buses and headway data. Fall back to the busiest route in the timetable.
  const recent = useAlerts({ type: "bunching", limit: 1 });
  const recentRoute = recent.data?.find((a) => a.route_id)?.route_id ?? null;
  const busiest = useBusiestRoute(!fromUrl && !recent.isLoading && !recentRoute);
  const routeId = fromUrl ?? recentRoute ?? busiest.data?.[0]?.route_id ?? null;

  const detail = useRoute(routeId);
  const headways = useRouteHeadways(routeId);
  const vehicles = useRouteVehicles(routeId);
  const bunching = useAlerts({ type: "bunching", routeId, limit: 500 });
  const [direction, setDirection] = useState(0);

  const route = detail.data?.route;
  const directions = detail.data?.directions ?? [];
  const dir = directions.find((d) => d.direction_id === direction) ?? directions[0];
  const directionId = dir?.direction_id ?? direction;

  const select = (r: RouteSummary | null) => {
    if (!r) return;
    setDirection(0);
    router.replace(`${pathname}?route=${encodeURIComponent(r.route_id)}`, { scroll: false });
  };

  const hours = useMemo(
    () => (headways.data?.hours ?? []).filter((h) => h.direction_id === directionId),
    [headways.data, directionId],
  );
  const stopDelays = useMemo(
    () => (headways.data?.stop_delays ?? []).filter((s) => s.direction_id === directionId),
    [headways.data, directionId],
  );
  const live = useMemo(() => vehicles.data ?? [], [vehicles.data]);

  const summary = useMemo(() => {
    const all = headways.data?.hours ?? [];
    const n = all.reduce((a, h) => a + h.headways, 0);
    const weighted = (f: (h: HeadwayHour) => number | null | undefined) =>
      n ? all.reduce((a, h) => a + (f(h) ?? 0) * h.headways, 0) / n : null;
    const withDelay = live.filter((v) => v.schedule_deviation_s != null);
    return {
      headways: n,
      bunchingRate: weighted((h) => h.bunching_rate),
      cov: weighted((h) => h.headway_cov),
      avgDelay: withDelay.length
        ? withDelay.reduce((a, v) => a + (v.schedule_deviation_s ?? 0), 0) / withDelay.length
        : null,
      onTime: withDelay.length ? (100 * withDelay.filter((v) => isOnTime(v.schedule_deviation_s)).length) / withDelay.length : null,
    };
  }, [headways.data, live]);

  return (
    <div className="mx-auto max-w-7xl p-4 md:p-6">
      <PageHeader
        title="Route Health"
        description="Is this route running like a timetable or like a convoy? Headway regularity and bunching come from the gold marts; live delay comes from the stream."
        action={<RouteSearch className="w-full sm:w-80" selected={route ?? null} onSelect={select} />}
      />

      {detail.isError ? (
        <ErrorState error={detail.error} onRetry={() => detail.refetch()} />
      ) : !routeId && !busiest.isLoading && !recent.isLoading ? (
        <EmptyState title="Pick a route to see its health" />
      ) : (
        <>
          <RouteHeader detail={detail.data} loading={!routeId || detail.isLoading} />

          <div className="mb-4 grid grid-cols-2 gap-3 lg:grid-cols-5">
            <Stat label="Buses live now" value={formatNumber(live.length)} loading={vehicles.isLoading} />
            <Stat
              label="Average live delay"
              value={formatDelay(summary.avgDelay)}
              tone={summary.avgDelay == null ? "default" : summary.avgDelay > 300 ? "bad" : summary.avgDelay > 120 ? "warn" : "good"}
              loading={vehicles.isLoading}
            />
            <Stat
              label="On time now"
              value={summary.onTime == null ? "–" : `${summary.onTime.toFixed(0)}%`}
              hint="1 min early to 5 min late"
              loading={vehicles.isLoading}
            />
            <Stat
              label="Bunching rate"
              value={summary.bunchingRate == null ? "–" : `${(summary.bunchingRate * 100).toFixed(1)}%`}
              hint="Gaps under ¼ of the usual"
              tone={summary.bunchingRate != null && summary.bunchingRate > 0.15 ? "bad" : "default"}
              loading={headways.isLoading}
            />
            <Stat
              label="Headway variation"
              value={summary.cov == null ? "–" : summary.cov.toFixed(2)}
              hint="CoV, 0 = evenly spaced"
              loading={headways.isLoading}
            />
          </div>

          {directions.length > 1 && (
            <div className="mb-4 flex items-center gap-3">
              <Segmented
                label="Direction"
                value={directionId}
                onChange={setDirection}
                options={directions.map((d) => ({
                  value: d.direction_id,
                  label: d.headsign ? `To ${d.headsign}` : `Direction ${d.direction_id}`,
                }))}
              />
            </div>
          )}

          <div className="grid gap-4 lg:grid-cols-2">
            <Card title="Headway by hour" subtitle="Mean gap between consecutive buses (bars) and how uneven it is (line)">
              <HeadwayChart hours={hours} loading={headways.isLoading} error={headways.error} />
            </Card>
            <Card
              title="Bunching timeline"
              subtitle="Each dot is a bunching alert: two buses on this route closer than the threshold"
              action={<Badge tone="warn">{bunching.data?.length ?? 0} events</Badge>}
            >
              <BunchingChart alerts={bunching.data ?? []} loading={bunching.isLoading} error={bunching.error} />
            </Card>
            <Card title="Delay distribution" subtitle="Schedule deviation of buses on this route right now">
              <DelayHistogram vehicles={live} loading={vehicles.isLoading} error={vehicles.error} />
            </Card>
            <Card title="Route map" subtitle="Shape, stops and live buses coloured by delay" bodyClassName="p-0">
              <div className="relative h-[300px] overflow-hidden rounded-b-xl">
                {dir ? (
                  <RouteMap
                    key={`${detail.data!.route.route_id}:${directionId}`}
                    detail={detail.data!}
                    directionId={directionId}
                    vehicles={live}
                  />
                ) : (
                  <Skeleton className="absolute inset-0 rounded-none" />
                )}
              </div>
            </Card>
          </div>

          <Card className="mt-4" title="Delay at each stop" subtitle="Average delay when buses pass each stop, in order along the route">
            <StopStrip stops={stopDelays} loading={headways.isLoading} />
          </Card>
        </>
      )}
    </div>
  );
}

function RouteHeader({ detail, loading }: { detail: RouteDetail | undefined; loading: boolean }) {
  const { requestFocus } = useFocus();
  const router = useRouter();
  if (loading || !detail) return <Skeleton className="mb-4 h-16 w-full" />;
  const r = detail.route;
  const first = detail.directions[0]?.stops[0];
  const facts = [
    r.service_class,
    r.length_km != null && `${r.length_km.toFixed(1)} km`,
    r.stops_count != null && `${r.stops_count} stops`,
    r.trips_per_weekday != null && `${r.trips_per_weekday} trips a weekday`,
    r.first_departure && r.last_departure && `${r.first_departure.slice(0, 5)} to ${r.last_departure.slice(0, 5)}`,
    r.avg_scheduled_speed_kmph != null && `${r.avg_scheduled_speed_kmph.toFixed(1)} km/h scheduled`,
  ].filter(Boolean);
  return (
    <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-card px-4 py-3">
      <div className="min-w-0">
        <div className="flex items-baseline gap-3">
          <span className="font-mono text-2xl font-semibold text-accent">{r.route_short_name}</span>
          <span className="truncate text-sm text-fg">{r.route_long_name}</span>
        </div>
        <div className="mt-0.5 text-xs text-muted">{facts.join(" · ")}</div>
      </div>
      {first && (
        <Button
          onClick={() => {
            requestFocus({ lon: first.lon, lat: first.lat, zoom: 12, routeId: r.route_id, routeShortName: r.route_short_name });
            router.push("/");
          }}
        >
          <MapPin size={14} /> Show on Live Map
        </Button>
      )}
    </div>
  );
}

function HeadwayChart({ hours, loading, error }: { hours: HeadwayHour[]; loading: boolean; error: unknown }) {
  const { theme } = useTheme();
  const option = useMemo<ChartOption>(() => {
    const base = baseOption(theme);
    const byHour = new Map(hours.map((h) => [h.hour, h]));
    const xs = Array.from({ length: 24 }, (_, h) => h).filter((h) => byHour.has(h));
    return {
      ...base,
      grid: { left: 36, right: 36, top: 32, bottom: 28 },
      legend: { ...(base.legend as object), show: true, top: 0, right: 0 },
      tooltip: { ...(base.tooltip as object), trigger: "axis" },
      xAxis: { ...(base.xAxis as object), type: "category", data: xs.map((h) => `${String(h).padStart(2, "0")}:00`) },
      yAxis: [
        { ...(base.yAxis as object), type: "value" },
        { ...(base.yAxis as object), type: "value", splitLine: { show: false } },
      ],
      series: [
        {
          name: "Mean headway (min)",
          type: "bar",
          barMaxWidth: 18,
          itemStyle: { color: rgbCss(COLORS.green, 0.75), borderRadius: [3, 3, 0, 0] },
          data: xs.map((h) => (byHour.get(h)!.mean_headway_s ?? 0) / 60),
          tooltip: { valueFormatter: (v: number) => `${v.toFixed(1)} min` },
        },
        {
          name: "Variation (CoV)",
          type: "line",
          yAxisIndex: 1,
          symbolSize: 5,
          itemStyle: { color: rgbCss(COLORS.amber) },
          data: xs.map((h) => byHour.get(h)!.headway_cov),
          tooltip: { valueFormatter: (v: number | null) => (v == null ? "–" : v.toFixed(2)) },
        },
      ],
    };
  }, [hours, theme]);

  if (loading) return <Skeleton className="h-64 w-full" />;
  if (error) return <ErrorState error={error} />;
  if (!hours.length)
    return (
      <EmptyState title="No headway data for this route yet">
        Headways need buses to pass the route&apos;s midpoint. Let the simulator run, then build the marts with{" "}
        <code className="font-mono">make serve</code>.
      </EmptyState>
    );
  return <Chart label="Mean headway and headway variation by hour" option={option} height={260} />;
}

function BunchingChart({ alerts, loading, error }: { alerts: Alert[]; loading: boolean; error: unknown }) {
  const { theme } = useTheme();
  const option = useMemo<ChartOption>(() => {
    const base = baseOption(theme);
    const c = CHART_COLORS[theme];
    return {
      ...base,
      grid: { left: 48, right: 16, top: 16, bottom: 28 },
      tooltip: {
        ...(base.tooltip as object),
        formatter: (p: { value: [number, number, string] }) =>
          `${formatIST(p.value[0], false)}<br/><b>${Math.round(p.value[1])} m</b> apart · ${escapeHtml(p.value[2])}`,
      },
      xAxis: {
        ...(base.xAxis as object),
        type: "time",
        axisLabel: { color: c.muted, fontSize: 11, formatter: (v: number) => formatIST(v, false) },
        splitLine: { show: false },
      },
      yAxis: { ...(base.yAxis as object), type: "value", name: "gap (m)", nameGap: 8, min: 0 },
      series: [
        {
          type: "scatter",
          symbolSize: 9,
          itemStyle: { color: rgbCss(COLORS.amber, 0.8), borderColor: rgbCss(COLORS.amber), borderWidth: 1 },
          data: alerts.map((a) => {
            const gap = Number((a.details as Record<string, unknown>)?.gap_m ?? 0);
            return [new Date(a.event_ts).getTime(), gap, (a.vehicle_ids ?? []).join(" & ")];
          }),
        },
      ],
    };
  }, [alerts, theme]);

  if (loading) return <Skeleton className="h-64 w-full" />;
  if (error) return <ErrorState error={error} />;
  if (!alerts.length)
    return <EmptyState title="No bunching on this route in the alert window">That is what a healthy route looks like.</EmptyState>;
  return <Chart label="Bunching alerts over time" option={option} height={260} />;
}

const DELAY_BINS = [-300, -60, 0, 60, 120, 180, 300, 600, 900, 1200];

function DelayHistogram({ vehicles, loading, error }: { vehicles: Vehicle[]; loading: boolean; error: unknown }) {
  const { theme } = useTheme();
  const delays = useMemo(
    () => vehicles.map((v) => v.schedule_deviation_s).filter((d): d is number => d != null),
    [vehicles],
  );
  const option = useMemo<ChartOption>(() => {
    const base = baseOption(theme);
    const edges = [-Infinity, ...DELAY_BINS, Infinity];
    const bins = edges.slice(0, -1).map((lo, i) => {
      const hi = edges[i + 1];
      const m = (x: number) => String(Math.round(x / 60)).replace("-", "−");
      const label = lo === -Infinity ? `< ${m(hi)}` : hi === Infinity ? `> ${m(lo)}` : `${m(lo)} to ${m(hi)}`;
      const mid = lo === -Infinity ? hi - 60 : hi === Infinity ? lo + 60 : (lo + hi) / 2;
      return { label, mid, count: delays.filter((d) => d >= lo && d < hi).length };
    });
    return {
      ...base,
      grid: { left: 36, right: 12, top: 16, bottom: 44 },
      tooltip: { ...(base.tooltip as object), trigger: "axis" },
      xAxis: {
        ...(base.xAxis as object),
        type: "category",
        data: bins.map((b) => b.label),
        name: "minutes late",
        nameLocation: "middle",
        nameGap: 30,
      },
      yAxis: { ...(base.yAxis as object), type: "value", minInterval: 1 },
      series: [
        {
          name: "Buses",
          type: "bar",
          barCategoryGap: "20%",
          data: bins.map((b) => ({ value: b.count, itemStyle: { color: rgbCss(delayColor(b.mid)), borderRadius: [3, 3, 0, 0] } })),
        },
      ],
    };
  }, [delays, theme]);

  if (loading) return <Skeleton className="h-64 w-full" />;
  if (error) return <ErrorState error={error} />;
  if (!delays.length)
    return <EmptyState title="No buses on this route right now">Delay shows up once the simulator runs this route.</EmptyState>;
  return <Chart label="Histogram of live delays" option={option} height={260} />;
}

function StopStrip({ stops, loading }: { stops: StopDelay[]; loading: boolean }) {
  if (loading) return <Skeleton className="h-16 w-full" />;
  if (!stops.length) return <EmptyState title="No stop delays for this direction yet" />;
  const worst = stops.reduce((a, s) => ((s.avg_delay_s ?? -Infinity) > (a.avg_delay_s ?? -Infinity) ? s : a));
  return (
    <div>
      <ol className="flex h-10 w-full gap-px overflow-hidden rounded-md" aria-label="Average delay by stop">
        {stops.map((s) => (
          <li
            key={s.stop_sequence}
            className="min-w-[3px] flex-1 transition-transform hover:scale-y-110"
            style={{ background: rgbCss(delayColor(s.avg_delay_s)) }}
            title={`${s.stop_sequence}. ${s.stop_name ?? "Stop"}: ${formatDelay(s.avg_delay_s)} average, ${formatDelay(s.p90_delay_s)} p90 (${s.observations} passes)`}
          />
        ))}
      </ol>
      <div className="mt-2 flex justify-between gap-4 text-xs text-muted">
        <span className="truncate">{stops[0].stop_name}</span>
        <span className="hidden truncate sm:block">
          Worst: <b className="text-fg">{worst.stop_name}</b> ({formatDelay(worst.avg_delay_s)})
        </span>
        <span className="truncate text-right">{stops[stops.length - 1].stop_name}</span>
      </div>
    </div>
  );
}

function RouteMap({ detail, directionId, vehicles }: { detail: RouteDetail; directionId: number; vehicles: Vehicle[] }) {
  const ref = useRef<MapRef>(null);
  const { theme } = useTheme();
  const dir = detail.directions.find((d) => d.direction_id === directionId) ?? detail.directions[0];
  const path = useMemo(() => (dir?.shape?.geometry.coordinates ?? []) as number[][], [dir]);

  const b = bounds(path.length ? path : (dir?.stops ?? []).map((s) => [s.lon, s.lat]));
  const initialView = b ? { bounds: b, fitBoundsOptions: { padding: 30 } } : undefined;

  const casing: [number, number, number, number] = theme === "dark" ? [11, 15, 20, 230] : [255, 255, 255, 230];
  const layers = [
    new PathLayer<{ path: number[][] }>({
      id: "rh-casing",
      data: [{ path }],
      getPath: (d) => d.path as [number, number][],
      getColor: casing,
      getWidth: 7,
      widthUnits: "pixels",
      capRounded: true,
      jointRounded: true,
    }),
    new PathLayer<{ path: number[][] }>({
      id: "rh-path",
      data: [{ path }],
      getPath: (d) => d.path as [number, number][],
      getColor: [...COLORS.green, 230],
      getWidth: 3.5,
      widthUnits: "pixels",
      capRounded: true,
      jointRounded: true,
    }),
    new ScatterplotLayer({
      id: "rh-stops",
      data: dir?.stops ?? [],
      getPosition: (s: { lon: number; lat: number }) => [s.lon, s.lat],
      getRadius: 3,
      radiusUnits: "pixels",
      getFillColor: casing,
      getLineColor: [...COLORS.green, 255],
      stroked: true,
      lineWidthUnits: "pixels",
      getLineWidth: 1.5,
      pickable: true,
    }),
    new ScatterplotLayer<Vehicle>({
      id: "rh-buses",
      data: vehicles,
      getPosition: (v) => [v.lon, v.lat],
      getRadius: 6,
      radiusUnits: "pixels",
      getFillColor: (v) => [...delayColor(v.schedule_deviation_s), 255],
      getLineColor: casing,
      stroked: true,
      lineWidthUnits: "pixels",
      getLineWidth: 2,
      pickable: true,
    }),
  ];

  return (
    <BaseMap
      ref={ref}
      label={`Map of route ${detail.route.route_short_name}`}
      layers={layers}
      initialView={initialView}
      getTooltip={(info: PickingInfo): Tooltip => {
        const o = info.object as (Vehicle & { stop_name?: string }) | undefined;
        if (!o) return null;
        if (info.layer?.id === "rh-buses")
          return tooltip(`<b>${escapeHtml(o.vehicle_id)}</b><br/>${formatDelay(o.schedule_deviation_s)} · ${formatNumber(o.speed_kmph)} km/h`);
        return tooltip(escapeHtml(o.stop_name));
      }}
    />
  );
}
