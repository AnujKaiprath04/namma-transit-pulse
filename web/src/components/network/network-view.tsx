"use client";

/** Network: the static shape of BMTC from the GTFS batch layer. Route lengths, service classes, stop frequency. */

import type { PickingInfo } from "@deck.gl/core";
import { ScatterplotLayer } from "@deck.gl/layers";
import { useEffect, useMemo, useRef, useState } from "react";
import type { MapRef } from "react-map-gl/maplibre";

import { baseOption, Chart, type ChartOption } from "@/components/chart";
import { BaseMap, escapeHtml, tooltip, type Tooltip } from "@/components/map/base-map";
import { useTheme } from "@/components/providers";
import { Card, EmptyState, ErrorState, PageHeader, Skeleton, Stat } from "@/components/ui";
import { useNetworkStats, useStopFrequency, type NetworkStats } from "@/lib/api";
import { COLORS, formatNumber, rgbCss, type RGB } from "@/lib/format";

import { MetroAccessCard } from "./metro-access";
import { WardCoverageCard } from "./ward-coverage";

type BusyStop = NetworkStats["busiest_stops"][number];
type FreqStop = [number, number, number];

/** Low to high frequency: slate to green to bright amber. */
function freqColor(dep: number): RGB {
  const t = Math.min(1, Math.log10(Math.max(1, dep)) / 4);
  const stops: [number, RGB][] = [
    [0, [70, 90, 110]],
    [0.55, COLORS.green],
    [1, [250, 204, 21]],
  ];
  for (let i = 1; i < stops.length; i++) {
    const [t1, c1] = stops[i];
    const [t0, c0] = stops[i - 1];
    if (t <= t1) {
      const k = (t - t0) / (t1 - t0);
      return [0, 1, 2].map((j) => Math.round(c0[j] + (c1[j] - c0[j]) * k)) as RGB;
    }
  }
  return stops[stops.length - 1][1];
}

export default function NetworkView() {
  const stats = useNetworkStats();
  const freq = useStopFrequency();
  const [flyTo, setFlyTo] = useState<BusyStop | null>(null);
  const d = stats.data;

  return (
    <div className="mx-auto max-w-7xl p-4 md:p-6">
      <PageHeader
        title="Network"
        description="BMTC's published timetable (GTFS) after the batch pipeline: route lengths, service classes and how often buses call at each stop on a weekday, how well each BBMP ward is served per resident, and how well buses reach each metro station."
      />
      {stats.isError ? (
        <ErrorState error={stats.error} onRetry={() => stats.refetch()} />
      ) : (
        <>
          <div className="mb-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Stat label="Routes" value={formatNumber(d?.routes)} loading={stats.isLoading} />
            <Stat label="Stops" value={formatNumber(d?.stops)} loading={stats.isLoading} />
            <Stat label="Trips a weekday" value={formatNumber(d?.trips_per_weekday)} loading={stats.isLoading} />
            <Stat
              label="Median route length"
              value={d?.median_route_km != null ? `${d.median_route_km.toFixed(1)} km` : "–"}
              loading={stats.isLoading}
            />
          </div>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-5">
            <Card
              className="lg:col-span-3"
              title="Stop frequency"
              subtitle="Every stop, sized and coloured by weekday departures"
              bodyClassName="p-0"
            >
              <div className="relative h-[460px] overflow-hidden rounded-b-xl">
                {freq.isError ? (
                  <ErrorState error={freq.error} onRetry={() => freq.refetch()} />
                ) : (
                  <FrequencyMap stops={(freq.data?.stops ?? []) as FreqStop[]} flyTo={flyTo} />
                )}
                <FreqLegend />
              </div>
            </Card>
            <Card className="lg:col-span-2" title="Busiest stops" subtitle="Weekday departures; click to find it on the map" bodyClassName="p-0">
              <BusiestStops stops={d?.busiest_stops ?? []} loading={stats.isLoading} onPick={setFlyTo} active={flyTo} />
            </Card>
            <WardCoverageCard />
            <MetroAccessCard />
            <Card className="lg:col-span-3" title="Route length" subtitle="Number of routes in each 5 km band">
              {stats.isLoading ? <Skeleton className="h-60 w-full" /> : <LengthChart data={d!} />}
            </Card>
            <Card className="lg:col-span-2" title="Service classes" subtitle="Routes per class, from the route number and name">
              {stats.isLoading ? <Skeleton className="h-60 w-full" /> : <ClassChart data={d!} />}
            </Card>
          </div>
        </>
      )}
    </div>
  );
}

function FrequencyMap({ stops, flyTo }: { stops: FreqStop[]; flyTo: BusyStop | null }) {
  const ref = useRef<MapRef>(null);
  const { theme } = useTheme();
  useEffect(() => {
    if (flyTo) ref.current?.flyTo({ center: [flyTo.lon, flyTo.lat], zoom: 14.5, duration: 1200 });
  }, [flyTo]);

  const layers = useMemo(
    () => [
      new ScatterplotLayer<FreqStop>({
        id: "stop-frequency",
        data: stops,
        getPosition: (s) => [s[0], s[1]],
        getRadius: (s) => 25 + Math.sqrt(s[2]) * 4,
        radiusUnits: "meters",
        radiusMinPixels: 1.2,
        radiusMaxPixels: 14,
        getFillColor: (s) => [...freqColor(s[2]), theme === "dark" ? 200 : 230],
        pickable: true,
        updateTriggers: { getFillColor: theme },
      }),
      ...(flyTo
        ? [
            new ScatterplotLayer<BusyStop>({
              id: "stop-picked",
              data: [flyTo],
              getPosition: (s) => [s.lon, s.lat],
              getRadius: 14,
              radiusUnits: "pixels",
              filled: false,
              stroked: true,
              getLineColor: [...COLORS.amber, 255],
              lineWidthUnits: "pixels",
              getLineWidth: 2.5,
            }),
          ]
        : []),
    ],
    [stops, theme, flyTo],
  );

  return (
    <BaseMap
      ref={ref}
      label="Map of all bus stops by weekday departures"
      layers={layers}
      getTooltip={(info: PickingInfo): Tooltip => {
        const s = info.object as FreqStop | undefined;
        return s && info.layer?.id === "stop-frequency" ? tooltip(`<b>${formatNumber(s[2])}</b> weekday departures`) : null;
      }}
    />
  );
}

function FreqLegend() {
  const ticks = [10, 100, 1000, 10000];
  return (
    <div className="pointer-events-none absolute bottom-3 left-3 rounded-lg border border-border bg-card/90 px-3 py-2 text-[11px] text-muted backdrop-blur">
      <div className="mb-1">Weekday departures</div>
      <div
        className="h-2 w-40 rounded"
        style={{ background: `linear-gradient(90deg, ${[1, 10, 100, 1000, 10000].map((d) => rgbCss(freqColor(d))).join(",")})` }}
      />
      <div className="tabular mt-0.5 flex w-40 justify-between font-mono">
        <span>1</span>
        {ticks.map((t) => (
          <span key={t}>{t >= 1000 ? `${t / 1000}k` : t}</span>
        ))}
      </div>
    </div>
  );
}

function BusiestStops({
  stops,
  loading,
  onPick,
  active,
}: {
  stops: BusyStop[];
  loading: boolean;
  onPick: (s: BusyStop) => void;
  active: BusyStop | null;
}) {
  if (loading)
    return (
      <div className="space-y-2 p-4">
        {Array.from({ length: 10 }, (_, i) => (
          <Skeleton key={i} className="h-7 w-full" />
        ))}
      </div>
    );
  if (!stops.length) return <EmptyState title="No stops loaded">Run the GTFS batch pipeline and export with make serve.</EmptyState>;
  const max = stops[0].weekday_departures;
  return (
    <ol className="max-h-[460px] divide-y divide-border overflow-y-auto">
      {stops.map((s, i) => (
        <li key={s.stop_id}>
          <button
            type="button"
            onClick={() => onPick(s)}
            aria-pressed={active?.stop_id === s.stop_id}
            className="group relative flex w-full items-center gap-3 px-4 py-2 text-left transition-colors hover:bg-card-2 aria-pressed:bg-card-2"
          >
            <span className="tabular w-5 shrink-0 font-mono text-xs text-subtle">{i + 1}</span>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-sm">{s.stop_name}</span>
              {s.stop_name_kn && <span className="block truncate text-xs text-muted" lang="kn">{s.stop_name_kn}</span>}
              <span
                className="mt-1 block h-1 rounded-full bg-accent/70"
                style={{ width: `${(100 * s.weekday_departures) / max}%` }}
                aria-hidden
              />
            </span>
            <span className="shrink-0 text-right">
              <span className="tabular block font-mono text-sm">{formatNumber(s.weekday_departures)}</span>
              <span className="block text-[11px] text-subtle">{s.routes_serving} routes</span>
            </span>
          </button>
        </li>
      ))}
    </ol>
  );
}

function LengthChart({ data }: { data: NetworkStats }) {
  const { theme } = useTheme();
  const option = useMemo<ChartOption>(() => {
    const base = baseOption(theme);
    const median = data.median_route_km;
    const label = (b: NetworkStats["length_histogram"][number]) =>
      b.max_km == null ? `${b.min_km}+` : `${b.min_km}–${b.max_km}`;
    const medianBucket = data.length_histogram.findIndex(
      (b) => median != null && median >= b.min_km && (b.max_km == null || median < b.max_km),
    );
    return {
      ...base,
      grid: { left: 40, right: 12, top: 20, bottom: 40 },
      tooltip: { ...(base.tooltip as object), trigger: "axis" },
      xAxis: {
        ...(base.xAxis as object),
        type: "category",
        data: data.length_histogram.map(label),
        name: "km",
        nameLocation: "middle",
        nameGap: 26,
      },
      yAxis: { ...(base.yAxis as object), type: "value", minInterval: 1 },
      series: [
        {
          name: "Routes",
          type: "bar",
          barCategoryGap: "15%",
          itemStyle: { color: rgbCss(COLORS.green, 0.8), borderRadius: [3, 3, 0, 0] },
          data: data.length_histogram.map((b) => b.routes),
          markLine:
            medianBucket >= 0
              ? {
                  symbol: "none",
                  silent: true,
                  lineStyle: { color: rgbCss(COLORS.amber), type: "dashed" },
                  label: { color: rgbCss(COLORS.amber), formatter: `median ${median?.toFixed(1)} km`, fontSize: 11 },
                  data: [{ xAxis: medianBucket }],
                }
              : undefined,
        },
      ],
    };
  }, [data, theme]);
  return <Chart label="Histogram of route lengths" option={option} height={250} />;
}

function ClassChart({ data }: { data: NetworkStats }) {
  const { theme } = useTheme();
  const option = useMemo<ChartOption>(() => {
    const base = baseOption(theme);
    const rows = [...data.service_classes].reverse();
    return {
      ...base,
      grid: { left: 110, right: 40, top: 8, bottom: 24 },
      tooltip: {
        ...(base.tooltip as object),
        trigger: "axis",
        axisPointer: { type: "shadow" },
        formatter: (ps: { dataIndex: number }[]) => {
          const r = rows[ps[0].dataIndex];
          return `<b>${escapeHtml(r.service_class)}</b><br/>${formatNumber(r.routes)} routes · ${formatNumber(r.trips_per_weekday)} trips a weekday`;
        },
      },
      xAxis: { ...(base.xAxis as object), type: "value", minInterval: 1 },
      yAxis: { ...(base.yAxis as object), type: "category", data: rows.map((r) => r.service_class), splitLine: { show: false } },
      series: [
        {
          type: "bar",
          barMaxWidth: 18,
          label: { show: true, position: "right", color: "inherit", fontSize: 11 },
          itemStyle: { color: rgbCss(COLORS.blue, 0.8), borderRadius: [0, 3, 3, 0] },
          data: rows.map((r) => r.routes),
        },
      ],
    };
  }, [data, theme]);
  return <Chart label="Routes by service class" option={option} height={250} />;
}
