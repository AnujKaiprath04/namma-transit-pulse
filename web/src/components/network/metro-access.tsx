"use client";

/**
 * Metro first and last mile: every Namma Metro station, coloured by how many buses an hour
 * stop within a five-minute walk at the morning peak, with the weakest links listed.
 * Colours are by rank among stations, like the ward map: Majestic alone has more buses
 * than the twenty quietest stations together, and a linear scale would hide the rest.
 */

import type { PickingInfo } from "@deck.gl/core";
import { PathLayer, ScatterplotLayer } from "@deck.gl/layers";
import { useEffect, useMemo, useRef, useState } from "react";
import type { MapRef } from "react-map-gl/maplibre";

import { BaseMap, escapeHtml, tooltip, type Tooltip } from "@/components/map/base-map";
import { useTheme } from "@/components/providers";
import { Card, EmptyState, ErrorState, Skeleton } from "@/components/ui";
import { useMetroNetwork, type MetroLine, type MetroStation } from "@/lib/api";
import { coverageColor, percentileRanks } from "@/lib/coverage";
import { formatNumber, rgbCss, type RGB } from "@/lib/format";
import { hexToRgb, lineLabel, lineStyles } from "@/lib/metro";

const WORST = 10;

export function MetroAccessCard() {
  const q = useMetroNetwork();
  const [picked, setPicked] = useState<MetroStation | null>(null);
  const data = q.data;

  const view = useMemo(() => {
    const stations = data?.stations ?? [];
    const ranks = percentileRanks(stations.map((s) => s.peak_bus_departures_per_hour));
    const rankOf = new Map(stations.map((s, i) => [s.station_id, ranks[i]]));
    const worst = [...stations].sort((a, b) => a.access_rank - b.access_rank).slice(0, WORST);
    return { rankOf, worst, styles: lineStyles(data?.lines ?? []) };
  }, [data]);

  if (q.isError) {
    return (
      <Card title="Metro first and last mile" className="lg:col-span-5">
        <ErrorState error={q.error} onRetry={() => q.refetch()} />
      </Card>
    );
  }
  if (!q.isLoading && !data) {
    return (
      <Card title="Metro first and last mile" className="lg:col-span-5">
        <EmptyState title="No metro data yet">Run make metro, then make export.</EmptyState>
      </Card>
    );
  }

  return (
    <>
      <Card
        className="lg:col-span-3"
        title="Metro first and last mile"
        subtitle={`Buses an hour within 400 m of each of ${data ? data.stations.length : "the"} Namma Metro stations, weekdays 8 to 10 AM`}
        bodyClassName="p-0"
      >
        <div className="relative h-[460px] overflow-hidden rounded-b-xl">
          {q.isLoading ? (
            <Skeleton className="h-full w-full rounded-none" />
          ) : (
            <MetroMap lines={data!.lines} stations={data!.stations} rankOf={view.rankOf} picked={picked} />
          )}
          {data && <MetroLegend lines={data.lines} />}
        </div>
      </Card>
      <Card
        className="lg:col-span-2"
        title="Weakest bus links"
        subtitle="Fewest buses an hour near the station at the morning peak; click to find it"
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
                <div className="text-subtle">Median walk to a bus stop</div>
                <div className="tabular font-mono text-sm text-fg">
                  {data!.median_nearest_bus_stop_m != null ? `${Math.round(data!.median_nearest_bus_stop_m)} m` : "–"}
                </div>
              </div>
              <div className="bg-card px-4 py-2">
                <div className="text-subtle">Stations with a Metro Feeder bus</div>
                <div className="tabular font-mono text-sm text-fg">
                  {data!.stations_with_feeder} of {data!.stations.length}
                </div>
              </div>
            </div>
            <ol className="max-h-[330px] divide-y divide-border overflow-y-auto">
              {view.worst.map((s) => (
                <li key={s.station_id}>
                  <button
                    type="button"
                    onClick={() => setPicked(s)}
                    aria-pressed={picked?.station_id === s.station_id}
                    className="flex w-full items-center gap-3 px-4 py-2 text-left transition-colors hover:bg-card-2 aria-pressed:bg-card-2"
                  >
                    <span className="flex shrink-0 gap-0.5" aria-hidden>
                      {s.lines.map((id) => (
                        <span key={id} className="h-3 w-1.5 rounded-sm" style={{ background: rgbCss(view.styles.get(id)?.color ?? [140, 150, 160]) }} />
                      ))}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-sm">{s.station_name}</span>
                      <span className="block truncate text-[11px] text-subtle">
                        {s.nearest_bus_stop_m != null ? `${Math.round(s.nearest_bus_stop_m)} m to a stop` : "no bus stop"} ·{" "}
                        {s.bus_routes_400m} routes · {s.feeder_routes ?? "no MF route"}
                      </span>
                    </span>
                    <span className="tabular shrink-0 text-right font-mono text-sm">
                      {Math.round(s.peak_bus_departures_per_hour)}
                      <span className="block text-[10px] text-subtle">buses/h</span>
                    </span>
                  </button>
                </li>
              ))}
            </ol>
            <p className="border-t border-border px-4 py-2 text-[11px] leading-snug text-subtle">
              Straight-line distance from the nearest station entrance; buses are timetabled departures, both
              directions. The metro timetable is unofficial (Vonter/bmrcl-gtfs, ODbL), built from BMRCL&apos;s published
              timings with intermediate stops interpolated.
            </p>
          </>
        )}
      </Card>
    </>
  );
}

function MetroMap({
  lines,
  stations,
  rankOf,
  picked,
}: {
  lines: MetroLine[];
  stations: MetroStation[];
  rankOf: Map<string, number>;
  picked: MetroStation | null;
}) {
  const ref = useRef<MapRef>(null);
  const { theme } = useTheme();
  const dark = theme === "dark";
  const styles = useMemo(() => lineStyles(lines), [lines]);
  useEffect(() => {
    if (picked) ref.current?.flyTo({ center: [picked.lon, picked.lat], zoom: 14.5, duration: 1200 });
  }, [picked]);

  const layers = useMemo(
    () => [
      new PathLayer<MetroLine>({
        id: "metro-casing",
        data: lines,
        getPath: (l) => l.coords as [number, number][],
        getColor: dark ? [11, 15, 20, 230] : [255, 255, 255, 230],
        getWidth: 8,
        widthUnits: "pixels",
        capRounded: true,
        jointRounded: true,
      }),
      new PathLayer<MetroLine>({
        id: "metro-lines",
        data: lines,
        getPath: (l) => l.coords as [number, number][],
        getColor: (l) => [...hexToRgb(l.color), 220] as [number, number, number, number],
        getWidth: 4,
        widthUnits: "pixels",
        capRounded: true,
        jointRounded: true,
      }),
      new ScatterplotLayer<MetroStation>({
        id: "metro-access",
        data: stations,
        getPosition: (s) => [s.lon, s.lat],
        getRadius: (s) => (s.station_id === picked?.station_id ? 10 : s.is_interchange ? 8 : 6.5),
        radiusUnits: "pixels",
        getFillColor: (s) => [...coverageColor(rankOf.get(s.station_id) ?? 0), 255] as [number, number, number, number],
        getLineColor: (s) =>
          s.station_id === picked?.station_id ? [255, 255, 255, 255] : dark ? [11, 15, 20, 255] : [255, 255, 255, 255],
        lineWidthUnits: "pixels",
        getLineWidth: (s) => (s.station_id === picked?.station_id ? 3 : 1.5),
        stroked: true,
        pickable: true,
        autoHighlight: true,
        highlightColor: [255, 255, 255, 80],
        updateTriggers: { getRadius: picked, getLineColor: [picked, dark], getLineWidth: picked, getFillColor: rankOf },
      }),
    ],
    [lines, stations, rankOf, picked, dark],
  );

  return (
    <BaseMap
      ref={ref}
      label="Map of Namma Metro stations coloured by bus service nearby"
      layers={layers}
      initialView={{ longitude: 77.615, latitude: 12.955, zoom: 10.15 }}
      getTooltip={(info: PickingInfo): Tooltip => {
        const s = info.object as MetroStation | undefined;
        if (!s || info.layer?.id !== "metro-access") return null;
        const kn = s.station_name_kn ? ` <span lang="kn">${escapeHtml(s.station_name_kn)}</span>` : "";
        return tooltip(
          `<b>${escapeHtml(s.station_name)}</b>${kn}<br/>` +
            `${escapeHtml(lineLabel(s, styles))} · ${s.peak_trains_per_hour} trains/h at peak<br/>` +
            `${Math.round(s.peak_bus_departures_per_hour)} buses/h within 400 m · ${s.bus_routes_400m} routes<br/>` +
            (s.nearest_bus_stop_m != null
              ? `Nearest stop ${escapeHtml(s.nearest_bus_stop ?? "")}, ${Math.round(s.nearest_bus_stop_m)} m<br/>`
              : "") +
            `${formatNumber(s.bus_departures_400m)} weekday bus departures` +
            (s.feeder_routes ? `<br/>Metro Feeder: ${escapeHtml(s.feeder_routes)}` : ""),
        );
      }}
    />
  );
}

function MetroLegend({ lines }: { lines: MetroLine[] }) {
  const ramp: RGB[] = [0, 0.25, 0.5, 0.75, 1].map((t) => coverageColor(t));
  return (
    <div className="pointer-events-none absolute right-3 top-3 rounded-lg border border-border bg-card/90 px-3 py-2 text-[11px] text-muted backdrop-blur">
      <div className="mb-1">Buses near the station, rank</div>
      <div className="h-2 w-40 rounded" style={{ background: `linear-gradient(90deg, ${ramp.map(rgbCss).join(",")})` }} />
      <div className="mt-0.5 flex w-40 justify-between">
        <span>fewest</span>
        <span>most</span>
      </div>
      <div className="mt-1.5 flex gap-2.5">
        {lines.map((l) => (
          <span key={l.route_id} className="flex items-center gap-1">
            <span className="h-1 w-3 rounded-full" style={{ background: rgbCss(hexToRgb(l.color)) }} />
            {l.line_name}
          </span>
        ))}
      </div>
    </div>
  );
}
