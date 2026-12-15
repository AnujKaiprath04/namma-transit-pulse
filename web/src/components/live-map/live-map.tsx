"use client";

/**
 * Live Map: every simulated bus, coloured by delay and gliding between GPS updates.
 *
 * Rendering: React re-renders this component once per WebSocket frame (about every 2-10 s);
 * a requestAnimationFrame loop inside <AnimatedLayers> rebuilds only the deck.gl layer
 * props each frame, so 300+ buses move at 60 fps without re-rendering the page.
 */

import type { PickingInfo } from "@deck.gl/core";
import { latLngToCell } from "h3-js";
import { Hexagon, Layers, TrainFront } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { MapRef } from "react-map-gl/maplibre";

import { ALERT_META, describeAlert } from "@/components/live/alert-meta";
import { BusDrawer } from "@/components/live-map/bus-drawer";
import { buildLayers, type DrawnBus, type HexSpeed } from "@/components/live-map/live-layers";
import { WhatIfPanel } from "@/components/live-map/whatif-panel";
import { BaseMap, escapeHtml, tooltip, type Tooltip } from "@/components/map/base-map";
import { useFocus, useLiveStore, useLiveVersion, useTheme } from "@/components/providers";
import { RouteSearch } from "@/components/route-search";
import { Stat } from "@/components/ui";
import {
  useConditions,
  useMetroNetwork,
  useNetworkSummary,
  useRoute,
  type Alert,
  type MetroLine,
  type MetroNetwork,
  type MetroStation,
  type RouteStop,
} from "@/lib/api";
import { COLORS, formatDelay, formatIST, formatMinutes, rgbCss } from "@/lib/format";
import { positionAt, simTime, sortedAlerts, type Track } from "@/lib/live";
import { hexToRgb } from "@/lib/metro";

const ALERT_WINDOW_MS = 15 * 60 * 1000; // pulse alerts from the last 15 simulated minutes
const H3_RES = 8;

export default function LiveMap() {
  const store = useLiveStore();
  const version = useLiveVersion();
  const { theme } = useTheme();
  const { focus, clearFocus } = useFocus();
  const mapRef = useRef<MapRef>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [route, setRoute] = useState<{ route_id: string; route_short_name: string } | null>(null);
  const [showHexes, setShowHexes] = useState(false);
  const [showMetro, setShowMetro] = useState(false);
  const metro = useMetroNetwork(showMetro).data ?? null;
  const [focusAlertId, setFocusAlertId] = useState<string | null>(null);
  const { data: routeDetail } = useRoute(route?.route_id);
  const whatIfEnabled = useConditions().data?.enabled ?? true;

  // "Show on Live Map" from Route Health: select the route during render (no effect cascade).
  if (focus?.routeId && !focus.alertId && route?.route_id !== focus.routeId) {
    setRoute({ route_id: focus.routeId, route_short_name: focus.routeShortName ?? "" });
  }

  // Requests from the Alerts page or a toast: fly there (and show the alert's route).
  useEffect(() => {
    if (!focus) return;
    const map = mapRef.current;
    if (!map) return;
    // A route request is handled below (select the route, then fit to it).
    if (!focus.routeId || focus.alertId) {
      map.flyTo({ center: [focus.lon, focus.lat], zoom: focus.zoom ?? 15, duration: 1200 });
    }
    setFocusAlertId(focus.alertId ?? null);
    clearFocus();
  }, [focus, clearFocus, version]);

  // Fit the map to a newly chosen route.
  useEffect(() => {
    if (!routeDetail || !mapRef.current) return;
    const coords = routeDetail.directions.flatMap((d) => d.shape?.geometry.coordinates ?? []);
    if (!coords.length) return;
    let [w, s, e, n] = [180, 90, -180, -90];
    for (const [lon, lat] of coords) {
      w = Math.min(w, lon);
      e = Math.max(e, lon);
      s = Math.min(s, lat);
      n = Math.max(n, lat);
    }
    mapRef.current.fitBounds(
      [
        [w, s],
        [e, n],
      ],
      { padding: { top: 90, bottom: 60, left: 40, right: selectedId ? 360 : 60 }, duration: 900, maxZoom: 15 },
    );
    // Only when the route changes, not when a bus is picked.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [routeDetail]);

  const tracks = store.state.tracks;
  const selected = selectedId ? tracks.get(selectedId)?.v : undefined;

  const alerts = useMemo(() => {
    void version;
    const sim = simTime(store.state);
    const cutoff = sim ? new Date(sim).getTime() - ALERT_WINDOW_MS : 0;
    return sortedAlerts(store.state).filter((a) => new Date(a.event_ts).getTime() >= cutoff);
  }, [store, version]);

  const hexes = useMemo<HexSpeed[] | null>(() => {
    void version;
    if (!showHexes) return null;
    const cells = new Map<string, { sum: number; n: number }>();
    for (const t of tracks.values()) {
      const v = t.v;
      if (v.speed_kmph === null || v.current_status === "STOPPED_AT") continue;
      const hex = latLngToCell(v.lat, v.lon, H3_RES);
      const c = cells.get(hex) ?? { sum: 0, n: 0 };
      c.sum += v.speed_kmph;
      c.n += 1;
      cells.set(hex, c);
    }
    return [...cells].map(([hex, c]) => ({ hex, speed: c.sum / c.n, buses: c.n }));
  }, [tracks, version, showHexes]);

  const onClick = useCallback((info: PickingInfo) => {
    const obj = info.object as unknown;
    if (info.layer?.id === "bus" && obj) {
      setSelectedId((obj as DrawnBus).id);
    } else if (!obj) {
      setSelectedId(null);
    }
  }, []);

  const getTooltip = useCallback((info: PickingInfo): Tooltip => {
    const o = info.object as unknown;
    if (!o) return null;
    switch (info.layer?.id) {
      case "bus": {
        const b = o as DrawnBus;
        return tooltip(
          `<b style="font-family:var(--font-mono)">${escapeHtml(b.label)}</b><br/><span style="color:${rgbCss(
            COLORS.grey,
          )}">${escapeHtml(formatDelay(b.delay))}</span>`,
        );
      }
      case "route-stops": {
        const s = o as RouteStop;
        return tooltip(
          `${escapeHtml(s.stop_name)}${s.stop_name_kn ? `<br/><span lang="kn">${escapeHtml(s.stop_name_kn)}</span>` : ""}`,
        );
      }
      case "alert-core": {
        const a = o as Alert;
        return tooltip(
          `<b style="color:${rgbCss(ALERT_META[a.alert_type].color)}">${ALERT_META[a.alert_type].label}</b> · ${formatIST(
            a.event_ts,
            false,
          )}<br/>${escapeHtml(describeAlert(a))}`,
        );
      }
      case "metro-stations": {
        const s = o as MetroStation;
        const kn = s.station_name_kn ? `<br/><span lang="kn">${escapeHtml(s.station_name_kn)}</span>` : "";
        const bus =
          s.nearest_bus_stop_m !== null
            ? `<br/><span style="color:${rgbCss(COLORS.grey)}">Bus stop ${Math.round(s.nearest_bus_stop_m)} m · ${Math.round(
                s.peak_bus_departures_per_hour,
              )} buses/h at peak</span>`
            : "";
        return tooltip(`<b>${escapeHtml(s.station_name)}</b> metro${kn}${bus}`);
      }
      case "metro-lines": {
        const l = o as MetroLine;
        return tooltip(
          `<b style="color:${rgbCss(hexToRgb(l.color))}">${escapeHtml(l.line_name)} Line</b><br/>${escapeHtml(
            l.route_long_name ?? "",
          )}`,
        );
      }
      case "congestion": {
        const h = o as HexSpeed;
        return tooltip(`${h.speed.toFixed(1)} km/h average<br/>${h.buses} moving bus${h.buses === 1 ? "" : "es"}`);
      }
      default:
        return null;
    }
  }, []);

  const conditions = store.state.conditions;
  const empty = store.status === "live" && tracks.size === 0;

  return (
    <div className="absolute inset-0">
      <AnimatedLayers
        mapRef={mapRef}
        tracks={tracks}
        version={version}
        selectedId={selectedId}
        routeId={route?.route_id ?? null}
        routeDetail={routeDetail}
        hexes={hexes}
        alerts={alerts}
        focusAlertId={focusAlertId}
        metro={showMetro ? metro : null}
        dark={theme === "dark"}
        onClick={onClick}
        getTooltip={getTooltip}
      />

      <div className="pointer-events-none absolute inset-x-3 top-3 z-10 flex flex-col gap-2 lg:flex-row lg:items-start">
        <RouteSearch
          className="pointer-events-auto w-full lg:w-80"
          selected={route}
          onSelect={(r) => {
            setRoute(r ? { route_id: r.route_id, route_short_name: r.route_short_name } : null);
          }}
        />
        <div className="flex flex-col items-end gap-2 lg:ml-auto">
          <KpiStrip />
          <div className="pointer-events-auto mr-10 flex gap-2 lg:mr-0">
            <LayerToggle
              on={showHexes}
              onToggle={() => setShowHexes((v) => !v)}
              title="Average speed of moving buses per H3 hexagon"
              icon={<Hexagon size={13} />}
              label="Congestion"
            />
            <LayerToggle
              on={showMetro}
              onToggle={() => setShowMetro((v) => !v)}
              title="Namma Metro lines and stations (unofficial timetable feed)"
              icon={<TrainFront size={13} />}
              label="Metro"
            />
          </div>
        </div>
      </div>

      <div className="absolute bottom-3 left-3 z-10 flex flex-col items-start gap-2">
        <WhatIfPanel conditions={conditions} enabled={whatIfEnabled} observedSpeedup={store.observedSpeedup} />
        <Legend hexes={showHexes} metro={showMetro ? metro : null} />
      </div>

      {empty && (
        <div className="pointer-events-none absolute inset-0 z-10 grid place-items-center">
          <div className="rounded-xl border border-border bg-overlay px-5 py-4 text-center text-sm">
            <div className="font-medium">No buses on the road</div>
            <div className="mt-1 text-xs text-muted">
              Start the simulator and the stream: <code className="font-mono">make simulate stream</code>
            </div>
          </div>
        </div>
      )}
      {store.status === "offline" && tracks.size === 0 && (
        <div className="pointer-events-none absolute inset-0 z-10 grid place-items-center">
          <div className="rounded-xl border border-border bg-overlay px-5 py-4 text-center text-sm">
            <div className="font-medium text-red">Live feed offline</div>
            <div className="mt-1 text-xs text-muted">Retrying… is the API running (make api)?</div>
          </div>
        </div>
      )}

      {selected && (
        <BusDrawer
          key={selected.vehicle_id}
          vehicle={selected}
          onClose={() => setSelectedId(null)}
          routeShown={route?.route_id === selected.route_id}
          onShowRoute={(id) => setRoute({ route_id: id, route_short_name: selected.route_short_name ?? id })}
          whatIfEnabled={whatIfEnabled}
        />
      )}
    </div>
  );
}

function AnimatedLayers({
  mapRef,
  tracks,
  version,
  selectedId,
  routeId,
  routeDetail,
  hexes,
  alerts,
  focusAlertId,
  metro,
  dark,
  onClick,
  getTooltip,
}: {
  mapRef: React.RefObject<MapRef | null>;
  tracks: Map<string, Track>;
  version: number;
  selectedId: string | null;
  routeId: string | null;
  routeDetail: ReturnType<typeof useRoute>["data"];
  hexes: HexSpeed[] | null;
  alerts: Alert[];
  focusAlertId: string | null;
  metro: MetroNetwork | null;
  dark: boolean;
  onClick: (info: PickingInfo) => void;
  getTooltip: (info: PickingInfo) => Tooltip;
}) {
  const [now, setNow] = useState(0);

  useEffect(() => {
    let raf = 0;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let last = 0;
    const loop = (t: number) => {
      // ~30 fps is plenty for buses; halves GPU work on laptops. Reduced motion: 2 fps.
      if (t - last > (reduce ? 500 : 33)) {
        last = t;
        setNow(t);
      }
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, []);

  const buses = useMemo<DrawnBus[]>(() => {
    void version;
    const out: DrawnBus[] = [];
    for (const t of tracks.values()) {
      const p = positionAt(t, now);
      out.push({
        id: t.v.vehicle_id,
        lon: p.lon,
        lat: p.lat,
        bearing: p.bearing,
        delay: t.v.schedule_deviation_s,
        routeId: t.v.route_id,
        label: `${t.v.route_short_name ?? "?"} · ${t.v.vehicle_id}`,
      });
    }
    return out;
  }, [tracks, version, now]);

  const layers = buildLayers({
    buses,
    selectedId,
    routeId,
    route: routeDetail,
    hexes,
    alerts,
    focusAlertId,
    metro,
    nowMs: now,
    dark,
  });

  return <BaseMap ref={mapRef} label="Live map of BMTC buses" layers={layers} onClick={onClick} getTooltip={getTooltip} />;
}

function KpiStrip() {
  const { data, isLoading, isError } = useNetworkSummary();
  const onTime = data?.on_time_pct ?? null;
  return (
    <div className="pointer-events-auto grid w-full grid-cols-2 gap-2 sm:grid-cols-4 lg:w-[36rem]">
      <Stat label="Active buses" value={data?.active_buses ?? "–"} loading={isLoading} hint={data ? `${data.routes_active} routes` : undefined} />
      <Stat
        label="Avg delay"
        value={data?.avg_delay_s !== undefined ? formatMinutes(data.avg_delay_s) : "–"}
        loading={isLoading}
        tone={data?.avg_delay_s && data.avg_delay_s > 300 ? "warn" : "default"}
      />
      <Stat
        label="On time"
        value={onTime !== null ? `${onTime.toFixed(0)}%` : "–"}
        loading={isLoading}
        tone={onTime === null ? "default" : onTime >= 80 ? "good" : onTime >= 60 ? "warn" : "bad"}
        hint="−1 to +5 min"
      />
      <Stat
        label="Bunching (1 h)"
        value={data?.bunching_events_last_hour ?? "–"}
        loading={isLoading}
        tone={data && data.bunching_events_last_hour > 0 ? "warn" : "default"}
        hint={isError ? "API unreachable" : "events"}
      />
    </div>
  );
}

function LayerToggle({
  on,
  onToggle,
  title,
  icon,
  label,
}: {
  on: boolean;
  onToggle: () => void;
  title: string;
  icon: React.ReactNode;
  label: string;
}) {
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onToggle}
      className={
        "flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs shadow " +
        (on ? "border-accent/60 bg-card text-accent" : "border-border bg-card text-muted hover:text-fg")
      }
      title={title}
    >
      {icon} {label}
    </button>
  );
}

function Legend({ hexes, metro }: { hexes: boolean; metro: MetroNetwork | null }) {
  const [open, setOpen] = useState(true);
  return (
    <div className="hidden rounded-xl border border-border bg-overlay px-3 py-2 text-[11px] text-muted backdrop-blur sm:block">
      <button type="button" onClick={() => setOpen((o) => !o)} className="flex items-center gap-1.5 font-medium text-fg" aria-expanded={open}>
        <Layers size={12} /> Legend
      </button>
      {open && (
        <div className="mt-1.5 space-y-1.5">
          <div className="flex items-center gap-2">
            <span className="h-2 w-24 rounded-full" style={{ background: `linear-gradient(90deg, ${rgbCss(COLORS.blue)}, ${rgbCss(COLORS.green)} 25%, ${rgbCss(COLORS.green)} 40%, ${rgbCss(COLORS.amber)} 60%, ${rgbCss(COLORS.red)})` }} />
            <span>early · on time · 5 min · 15 min late</span>
          </div>
          {hexes && (
            <div className="flex items-center gap-2">
              <span className="h-2 w-24 rounded-full" style={{ background: `linear-gradient(90deg, ${rgbCss(COLORS.red)}, ${rgbCss(COLORS.amber)}, ${rgbCss(COLORS.green)})` }} />
              <span>8 · 15 · 25+ km/h</span>
            </div>
          )}
          {metro && (
            <div className="flex items-center gap-3">
              {metro.lines.map((l) => (
                <span key={l.route_id} className="flex items-center gap-1">
                  <span className="h-1 w-3 rounded-full" style={{ background: rgbCss(hexToRgb(l.color)) }} />
                  {l.line_name}
                </span>
              ))}
            </div>
          )}
          <div className="flex items-center gap-3">
            {(["bunching", "stall", "congestion"] as const).map((t) => (
              <span key={t} className="flex items-center gap-1">
                <span className="h-2 w-2 rounded-full" style={{ background: rgbCss(ALERT_META[t].color) }} />
                {ALERT_META[t].label}
              </span>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
