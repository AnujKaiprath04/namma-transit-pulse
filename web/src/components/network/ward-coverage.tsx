"use client";

/**
 * Ward coverage: a choropleth of BBMP wards by how well bus stops serve their residents,
 * with the least-served wards listed beside it. Colours are by rank (quantiles), not by raw
 * value: every metric is heavily skewed by a few central wards, and a linear scale would
 * paint the rest of the city one colour.
 */

import type { PickingInfo } from "@deck.gl/core";
import { GeoJsonLayer } from "@deck.gl/layers";
import { useEffect, useMemo, useRef, useState } from "react";
import type { MapRef } from "react-map-gl/maplibre";

import { BaseMap, escapeHtml, tooltip, type Tooltip } from "@/components/map/base-map";
import { useTheme } from "@/components/providers";
import { Card, EmptyState, ErrorState, Segmented, Skeleton } from "@/components/ui";
import { useWardCoverage, type WardFeature, type WardProperties } from "@/lib/api";
import { coverageColor, percentileRanks } from "@/lib/coverage";
import { formatNumber, rgbCss } from "@/lib/format";

type Metric = "stops_per_10k" | "departures_per_1k" | "walk_access_pct";

const METRICS: Record<Metric, { label: string; short: string; list: string; format: (w: WardProperties) => string }> = {
  stops_per_10k: {
    label: "Stops per 10,000 residents",
    short: "Stops",
    list: "stops per 10k",
    format: (w) => w.stops_per_10k.toFixed(1),
  },
  departures_per_1k: {
    label: "Weekday departures per 1,000 residents",
    short: "Trips",
    list: "departures per 1k",
    format: (w) => formatNumber(Math.round(w.departures_per_1k)),
  },
  walk_access_pct: {
    label: "Share of the ward within 400 m of a stop",
    short: "Walk",
    list: "walk access",
    format: (w) => `${Math.round(w.walk_access_pct)}%`,
  },
};

export function WardCoverageCard() {
  const q = useWardCoverage();
  const [metric, setMetric] = useState<Metric>("stops_per_10k");
  const [picked, setPicked] = useState<WardProperties | null>(null);
  const data = q.data;

  const ranked = useMemo(() => {
    const features = data?.features ?? [];
    const ranks = percentileRanks(features.map((f) => f.properties[metric]));
    const byWard = new Map(features.map((f, i) => [f.properties.ward_no, ranks[i]]));
    const worst = [...features].sort((a, b) => a.properties[metric] - b.properties[metric]).slice(0, 10);
    return { byWard, worst };
  }, [data, metric]);

  const header = (
    <Segmented<Metric>
      label="Coverage measure"
      value={metric}
      onChange={setMetric}
      options={(Object.keys(METRICS) as Metric[]).map((m) => ({ value: m, label: METRICS[m].short }))}
    />
  );

  if (q.isError) {
    return (
      <Card title="Coverage by ward" className="lg:col-span-5">
        <ErrorState error={q.error} onRetry={() => q.refetch()} />
      </Card>
    );
  }
  if (!q.isLoading && !data) {
    return (
      <Card title="Coverage by ward" className="lg:col-span-5">
        <EmptyState title="No ward data yet">Run make wards, then make export.</EmptyState>
      </Card>
    );
  }

  return (
    <>
      <Card
        className="lg:col-span-3"
        title="Coverage by ward"
        subtitle={`${METRICS[metric].label}, coloured by rank across ${data ? `the ${data.features.length}` : "all"} BBMP wards`}
        action={header}
        bodyClassName="p-0"
      >
        <div className="relative h-[460px] overflow-hidden rounded-b-xl">
          {q.isLoading ? (
            <Skeleton className="h-full w-full rounded-none" />
          ) : (
            <WardMap features={data!.features} metric={metric} ranks={ranked.byWard} picked={picked} />
          )}
          <CoverageLegend />
        </div>
      </Card>
      <Card
        className="lg:col-span-2"
        title="Least served wards"
        subtitle={`Lowest ${METRICS[metric].list}; click to find it on the map`}
        bodyClassName="p-0"
      >
        {q.isLoading ? (
          <div className="space-y-2 p-4">
            {Array.from({ length: 8 }, (_, i) => (
              <Skeleton key={i} className="h-7 w-full" />
            ))}
          </div>
        ) : (
          <>
            <div className="grid grid-cols-2 gap-px border-b border-border bg-border text-xs">
              <div className="bg-card px-4 py-2">
                <div className="text-subtle">Median stops / 10k</div>
                <div className="tabular font-mono text-sm text-fg">{data!.median_stops_per_10k?.toFixed(1) ?? "–"}</div>
              </div>
              <div className="bg-card px-4 py-2">
                <div className="text-subtle">Residents in wards mostly beyond 400 m</div>
                <div className="tabular font-mono text-sm text-fg">
                  {data!.population_low_walk_access_pct != null ? `${data!.population_low_walk_access_pct}%` : "–"}
                </div>
              </div>
            </div>
            <ol className="max-h-[330px] divide-y divide-border overflow-y-auto">
              {ranked.worst.map((f) => {
                const w = f.properties;
                return (
                  <li key={w.ward_no}>
                    <button
                      type="button"
                      onClick={() => setPicked(w)}
                      aria-pressed={picked?.ward_no === w.ward_no}
                      className="flex w-full items-center gap-3 px-4 py-2 text-left transition-colors hover:bg-card-2 aria-pressed:bg-card-2"
                    >
                      <span
                        className="h-3 w-3 shrink-0 rounded-sm"
                        style={{ background: rgbCss(coverageColor(ranked.byWard.get(w.ward_no) ?? 0)) }}
                        aria-hidden
                      />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm">{w.ward_name}</span>
                        <span className="block truncate text-[11px] text-subtle">
                          Ward {w.ward_no} · {formatNumber(w.population)} residents · {w.stops} {w.stops === 1 ? "stop" : "stops"}
                        </span>
                      </span>
                      <span className="tabular shrink-0 font-mono text-sm">{METRICS[metric].format(w)}</span>
                    </button>
                  </li>
                );
              })}
            </ol>
            <p className="border-t border-border px-4 py-2 text-[11px] leading-snug text-subtle">
              Population is Census 2011 on the 2010 ward map (the latest published by ward), so rates
              per resident are optimistic, most in fast-grown edge wards. Boundaries: DataMeet, CC BY-SA 2.5 IN.
            </p>
          </>
        )}
      </Card>
    </>
  );
}

function WardMap({
  features,
  metric,
  ranks,
  picked,
}: {
  features: WardFeature[];
  metric: Metric;
  ranks: Map<number, number>;
  picked: WardProperties | null;
}) {
  const ref = useRef<MapRef>(null);
  const { theme } = useTheme();
  useEffect(() => {
    if (picked) ref.current?.flyTo({ center: [picked.centroid_lon, picked.centroid_lat], zoom: 13, duration: 1200 });
  }, [picked]);

  const layers = useMemo(
    () => [
      new GeoJsonLayer<WardProperties>({
        id: "wards",
        // deck.gl's GeoJSON typings are looser than the API's; the shapes are identical.
        data: { type: "FeatureCollection", features } as never,
        filled: true,
        stroked: true,
        getFillColor: (f) => [...coverageColor(ranks.get(f.properties.ward_no) ?? 0), theme === "dark" ? 150 : 170],
        getLineColor: (f) =>
          f.properties.ward_no === picked?.ward_no
            ? [255, 255, 255, 255]
            : theme === "dark"
              ? [15, 18, 24, 200]
              : [255, 255, 255, 220],
        getLineWidth: (f) => (f.properties.ward_no === picked?.ward_no ? 3 : 1),
        lineWidthUnits: "pixels",
        pickable: true,
        autoHighlight: true,
        highlightColor: [255, 255, 255, 60],
        updateTriggers: { getFillColor: [metric, ranks, theme], getLineColor: [picked, theme], getLineWidth: picked },
      }),
    ],
    [features, metric, ranks, theme, picked],
  );

  return (
    <BaseMap
      ref={ref}
      label="Map of BBMP wards coloured by bus stop coverage"
      layers={layers}
      initialView={{ longitude: 77.59, latitude: 12.97, zoom: 10.4 }}
      getTooltip={(info: PickingInfo): Tooltip => {
        const f = info.object as { properties: WardProperties } | undefined;
        if (!f || info.layer?.id !== "wards") return null;
        const w = f.properties;
        return tooltip(
          `<b>${escapeHtml(w.ward_name)}</b> · ward ${w.ward_no}<br/>` +
            `${formatNumber(w.population)} residents (2011) · ${w.area_sq_km.toFixed(1)} km²<br/>` +
            `${w.stops} ${w.stops === 1 ? "stop" : "stops"} · ${w.stops_per_10k.toFixed(1)} per 10k<br/>` +
            `${formatNumber(w.weekday_departures)} weekday departures · ${w.routes_serving} routes<br/>` +
            `${Math.round(w.walk_access_pct)}% within 400 m of a stop`,
        );
      }}
    />
  );
}

function CoverageLegend() {
  return (
    <div className="pointer-events-none absolute bottom-3 left-3 rounded-lg border border-border bg-card/90 px-3 py-2 text-[11px] text-muted backdrop-blur">
      <div className="mb-1">Rank among wards</div>
      <div
        className="h-2 w-40 rounded"
        style={{ background: `linear-gradient(90deg, ${[0, 0.25, 0.5, 0.75, 1].map((t) => rgbCss(coverageColor(t))).join(",")})` }}
      />
      <div className="mt-0.5 flex w-40 justify-between">
        <span>least served</span>
        <span>best</span>
      </div>
    </div>
  );
}
