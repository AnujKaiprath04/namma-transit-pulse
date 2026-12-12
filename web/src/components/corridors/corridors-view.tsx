"use client";

/** Corridors: pick an arterial, see its hour x weekday speed heatmap and its hexes on a map. */

import type { PickingInfo } from "@deck.gl/core";
import { H3HexagonLayer } from "@deck.gl/geo-layers";
import { PathLayer } from "@deck.gl/layers";
import { useMemo, useRef, useState } from "react";
import type { MapRef } from "react-map-gl/maplibre";

import { baseOption, Chart, CHART_COLORS, type ChartOption } from "@/components/chart";
import { BaseMap, tooltip, type Tooltip } from "@/components/map/base-map";
import { bounds } from "@/components/map/fit";
import { useTheme } from "@/components/providers";
import { Badge, Button, Card, EmptyState, ErrorState, PageHeader, Skeleton, Stat } from "@/components/ui";
import { useCorridorHeatmap, useCorridors, useCorridorSpeed, type CorridorSpeed } from "@/lib/api";
import { COLORS, rgbCss, speedColor, WEEKDAYS } from "@/lib/format";

type Hex = CorridorSpeed["hexes"][number];

export default function CorridorsView() {
  const corridors = useCorridors();
  const [id, setId] = useState<string | null>(null);
  const [cell, setCell] = useState<{ weekday: number; hour: number } | null>(null);
  const { theme } = useTheme();
  const corridorId = id ?? corridors.data?.[0]?.corridor_id ?? null;
  const corridor = corridors.data?.find((c) => c.corridor_id === corridorId);
  const heat = useCorridorHeatmap(corridorId);
  const speed = useCorridorSpeed({
    corridor: corridorId,
    hour: cell?.hour ?? null,
    weekday: cell?.weekday ?? null,
    enabled: !!corridorId,
  });

  const cells = useMemo(() => heat.data?.cells ?? [], [heat.data]);
  const stats = useMemo(() => {
    if (!cells.length) return null;
    const obs = cells.reduce((a, c) => a + c.observations, 0);
    const avg = cells.reduce((a, c) => a + c.avg_speed_kmph * c.observations, 0) / obs;
    const slow = cells.reduce((a, c) => (c.avg_speed_kmph < a.avg_speed_kmph ? c : a));
    const fast = cells.reduce((a, c) => (c.avg_speed_kmph > a.avg_speed_kmph ? c : a));
    return { avg, slow, fast, obs };
  }, [cells]);

  const option = useMemo<ChartOption>(() => {
    const c = CHART_COLORS[theme];
    const base = baseOption(theme);
    return {
      ...base,
      grid: { left: 44, right: 12, top: 8, bottom: 64 },
      tooltip: {
        ...(base.tooltip as object),
        formatter: (p: { value: [number, number, number, number] }) =>
          `${WEEKDAYS[p.value[1]]} ${String(p.value[0]).padStart(2, "0")}:00<br/><b>${p.value[2].toFixed(1)} km/h</b> · ${p.value[3]} GPS points`,
      },
      xAxis: {
        ...(base.xAxis as object),
        type: "category",
        data: Array.from({ length: 24 }, (_, h) => String(h).padStart(2, "0")),
        splitArea: { show: false },
        name: "Hour (IST)",
        nameLocation: "middle",
        nameGap: 26,
      },
      yAxis: { ...(base.yAxis as object), type: "category", data: [...WEEKDAYS], inverse: true, splitLine: { show: false } },
      visualMap: {
        dimension: 2, // speed; the 4th value is the GPS point count for the tooltip
        min: 5,
        max: 30,
        calculable: false,
        orient: "horizontal",
        left: "center",
        bottom: 0,
        itemWidth: 10,
        itemHeight: 140,
        text: ["30 km/h", "5"],
        textStyle: { color: c.muted, fontSize: 11 },
        inRange: { color: [rgbCss(COLORS.red), rgbCss(COLORS.amber), rgbCss(COLORS.green)] },
      },
      series: [
        {
          type: "heatmap",
          data: cells.map((x) => [x.hour, x.weekday - 1, x.avg_speed_kmph, x.observations]),
          itemStyle: { borderColor: c.card, borderWidth: 2, borderRadius: 3 },
          emphasis: { itemStyle: { borderColor: c.fg, borderWidth: 1 } },
        },
      ],
    };
  }, [cells, theme]);

  return (
    <div className="mx-auto max-w-7xl p-4 md:p-6">
      <PageHeader
        title="Corridors"
        description="How fast buses move along Bengaluru's main arterials, by hour and day, from observed (simulated) GPS. Corridors are approximate waypoint lines turned into H3 hexagons."
      />
      {corridors.isError ? (
        <ErrorState error={corridors.error} onRetry={() => corridors.refetch()} />
      ) : (
        <div className="mb-4 flex flex-wrap gap-2" role="tablist" aria-label="Corridor">
          {corridors.isLoading
            ? Array.from({ length: 5 }, (_, i) => <Skeleton key={i} className="h-8 w-40" />)
            : corridors.data!.map((c) => (
                <button
                  key={c.corridor_id}
                  role="tab"
                  aria-selected={c.corridor_id === corridorId}
                  onClick={() => {
                    setId(c.corridor_id);
                    setCell(null);
                  }}
                  className={
                    "rounded-lg border px-3 py-1.5 text-sm transition-colors " +
                    (c.corridor_id === corridorId
                      ? "border-accent/50 bg-accent/10 text-fg"
                      : "border-border bg-card text-muted hover:text-fg")
                  }
                >
                  {c.name.split(" (")[0]}
                </button>
              ))}
        </div>
      )}

      <div className="mb-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Average speed" value={stats ? `${stats.avg.toFixed(1)} km/h` : "–"} loading={heat.isLoading} />
        <Stat
          label="Slowest slot"
          value={stats ? `${stats.slow.avg_speed_kmph.toFixed(1)} km/h` : "–"}
          hint={stats ? `${WEEKDAYS[stats.slow.weekday - 1]} ${String(stats.slow.hour).padStart(2, "0")}:00` : undefined}
          tone="bad"
          loading={heat.isLoading}
        />
        <Stat
          label="Fastest slot"
          value={stats ? `${stats.fast.avg_speed_kmph.toFixed(1)} km/h` : "–"}
          hint={stats ? `${WEEKDAYS[stats.fast.weekday - 1]} ${String(stats.fast.hour).padStart(2, "0")}:00` : undefined}
          tone="good"
          loading={heat.isLoading}
        />
        <Stat
          label="Length"
          value={corridor ? `${corridor.length_km} km` : "–"}
          hint={corridor ? `${corridor.cells} hexagons` : undefined}
          loading={corridors.isLoading}
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-5">
        <Card
          className="lg:col-span-3"
          title="Speed by hour and weekday"
          subtitle="Click a cell to map that hour"
          action={cell && <Button size="sm" variant="ghost" onClick={() => setCell(null)}>All hours</Button>}
        >
          {heat.isLoading ? (
            <Skeleton className="h-72 w-full" />
          ) : heat.isError ? (
            <ErrorState error={heat.error} onRetry={() => heat.refetch()} />
          ) : cells.length === 0 ? (
            <EmptyState title="No speed data on this corridor yet">
              Let the simulator and stream run for a while, then build the marts with{" "}
              <code className="font-mono">make serve</code>.
            </EmptyState>
          ) : (
            <Chart
              label={`Speed heatmap for ${corridor?.name ?? "corridor"}`}
              option={option}
              height={300}
              onClick={(p) => {
                const v = p.value as [number, number] | undefined;
                if (v) setCell({ hour: v[0], weekday: v[1] + 1 });
              }}
            />
          )}
        </Card>
        <Card
          className="lg:col-span-2"
          title="On the map"
          subtitle={cell ? `${WEEKDAYS[cell.weekday - 1]} ${String(cell.hour).padStart(2, "0")}:00` : "All hours"}
          bodyClassName="p-0"
          action={<Badge>{speed.data?.hexes.length ?? 0} hexes with data</Badge>}
        >
          <div className="relative h-[340px] overflow-hidden rounded-b-xl">
            {corridor && (
              <CorridorMap key={corridor.corridor_id} waypoints={corridor.waypoints} hexes={speed.data?.hexes ?? []} />
            )}
          </div>
        </Card>
      </div>
    </div>
  );
}

function CorridorMap({ waypoints, hexes }: { waypoints: number[][]; hexes: Hex[] }) {
  const ref = useRef<MapRef>(null);
  const { theme } = useTheme();
  const dark = theme === "dark";

  const layers = [
    new PathLayer<{ path: number[][] }>({
      id: "corridor-line",
      data: [{ path: waypoints }],
      getPath: (d) => d.path as [number, number][],
      getColor: dark ? [230, 237, 243, 120] : [15, 23, 32, 120],
      getWidth: 2,
      widthUnits: "pixels",
    }),
    new H3HexagonLayer<Hex>({
      id: "corridor-hexes",
      data: hexes,
      getHexagon: (h) => h.h3_cell,
      getFillColor: (h) => [...speedColor(h.avg_speed_kmph), 150] as [number, number, number, number],
      getLineColor: (h) => [...speedColor(h.avg_speed_kmph), 230] as [number, number, number, number],
      lineWidthUnits: "pixels",
      getLineWidth: 1,
      extruded: false,
      pickable: true,
    }),
  ];
  const b = bounds(waypoints);
  const initialView = b ? { bounds: b, fitBoundsOptions: { padding: 40 } } : undefined;

  return (
    <BaseMap
      ref={ref}
      label="Corridor hexagons coloured by average speed"
      layers={layers}
      initialView={initialView}
      getTooltip={(info: PickingInfo): Tooltip => {
        const h = info.object as Hex | undefined;
        return h ? tooltip(`<b>${h.avg_speed_kmph?.toFixed(1) ?? "–"} km/h</b><br/>${h.observations} GPS points · ${h.vehicles} buses`) : null;
      }}
    />
  );
}
