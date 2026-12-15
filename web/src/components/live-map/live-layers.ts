/**
 * deck.gl layers for the Live Map, built from plain data so they are cheap to rebuild every
 * animation frame (deck.gl diffs props and only re-uploads changed attributes).
 */

import type { Layer } from "@deck.gl/core";
import { H3HexagonLayer } from "@deck.gl/geo-layers";
import { IconLayer, PathLayer, ScatterplotLayer } from "@deck.gl/layers";

import { BUS_ATLAS, BUS_MAPPING } from "@/components/map/bus-icon";
import { ALERT_META } from "@/components/live/alert-meta";
import type { Alert, MetroNetwork, MetroLine, MetroStation, RouteDetail } from "@/lib/api";
import { delayColor, speedColor, type RGB } from "@/lib/format";
import { hexToRgb, lineStyles, stationColor } from "@/lib/metro";

export interface DrawnBus {
  id: string;
  lon: number;
  lat: number;
  bearing: number;
  delay: number | null;
  routeId: string | null;
  label: string;
}

export interface HexSpeed {
  hex: string;
  speed: number;
  buses: number;
}

export interface LayerInput {
  buses: DrawnBus[];
  selectedId: string | null;
  routeId: string | null;
  route: RouteDetail | undefined;
  hexes: HexSpeed[] | null;
  alerts: Alert[];
  focusAlertId: string | null;
  metro: MetroNetwork | null;
  nowMs: number;
  dark: boolean;
}

const PULSE_MS = 1800;

export function buildLayers(input: LayerInput): Layer[] {
  const { buses, selectedId, routeId, route, hexes, alerts, nowMs, dark } = input;
  const layers: Layer[] = [];
  const dim = (id: string | null) => routeId !== null && id !== routeId;

  if (hexes) {
    layers.push(
      new H3HexagonLayer<HexSpeed>({
        id: "congestion",
        data: hexes,
        getHexagon: (d) => d.hex,
        getFillColor: (d) => [...speedColor(d.speed), dark ? 90 : 110] as [number, number, number, number],
        getLineColor: (d) => [...speedColor(d.speed), 180] as [number, number, number, number],
        lineWidthUnits: "pixels",
        getLineWidth: 1,
        stroked: true,
        filled: true,
        extruded: false,
        pickable: true,
      }),
    );
  }

  if (input.metro) layers.push(...metroLayers(input.metro, dark, routeId !== null));

  if (route) {
    const paths = route.directions
      .filter((d) => d.shape)
      .map((d) => ({ dir: d.direction_id, headsign: d.headsign, path: d.shape!.geometry.coordinates }));
    layers.push(
      new PathLayer<(typeof paths)[number]>({
        id: "route-casing",
        data: paths,
        getPath: (d) => d.path as [number, number][],
        getColor: dark ? [11, 15, 20, 220] : [255, 255, 255, 230],
        getWidth: 9,
        widthUnits: "pixels",
        capRounded: true,
        jointRounded: true,
      }),
      new PathLayer<(typeof paths)[number]>({
        id: "route-path",
        data: paths,
        getPath: (d) => d.path as [number, number][],
        getColor: (d) => (d.dir === 0 ? [43, 182, 115, 240] : [77, 163, 255, 220]),
        getWidth: 4,
        widthUnits: "pixels",
        capRounded: true,
        jointRounded: true,
        pickable: true,
      }),
    );
    const stops = route.directions.flatMap((d) => d.stops.map((s) => ({ ...s, dir: d.direction_id })));
    layers.push(
      new ScatterplotLayer<(typeof stops)[number]>({
        id: "route-stops",
        data: stops,
        getPosition: (s) => [s.lon, s.lat],
        getRadius: 4,
        radiusUnits: "pixels",
        getFillColor: dark ? [230, 237, 243] : [15, 23, 32],
        getLineColor: (s) => (s.dir === 0 ? [43, 182, 115] : [77, 163, 255]),
        lineWidthUnits: "pixels",
        getLineWidth: 2,
        stroked: true,
        pickable: true,
      }),
    );
  }

  // Alert pulses: expanding rings that fade, one cycle every PULSE_MS.
  const phase = (nowMs % PULSE_MS) / PULSE_MS;
  const pulsing = alerts.filter((a) => a.lat !== null && a.lon !== null);
  if (pulsing.length) {
    layers.push(
      new ScatterplotLayer<Alert>({
        id: "alert-pulse",
        data: pulsing,
        getPosition: (a) => [a.lon!, a.lat!],
        getRadius: (a) => (a.alert_id === input.focusAlertId ? 14 : 8) + 26 * phase,
        radiusUnits: "pixels",
        filled: false,
        stroked: true,
        lineWidthUnits: "pixels",
        getLineWidth: 2,
        getLineColor: (a) => [...ALERT_META[a.alert_type].color, Math.round(230 * (1 - phase))] as [number, number, number, number],
        updateTriggers: { getRadius: [phase, input.focusAlertId], getLineColor: [phase] },
      }),
      new ScatterplotLayer<Alert>({
        id: "alert-core",
        data: pulsing,
        getPosition: (a) => [a.lon!, a.lat!],
        getRadius: 5,
        radiusUnits: "pixels",
        getFillColor: (a) => [...ALERT_META[a.alert_type].color, 230] as [number, number, number, number],
        stroked: true,
        getLineColor: dark ? [11, 15, 20] : [255, 255, 255],
        lineWidthUnits: "pixels",
        getLineWidth: 1.5,
        pickable: true,
      }),
    );
  }

  const busColor = (b: DrawnBus): [number, number, number, number] => {
    const c: RGB = delayColor(b.delay);
    return [...c, dim(b.routeId) ? 70 : 255];
  };
  const haloColor = (b: DrawnBus): [number, number, number, number] =>
    b.id === selectedId
      ? [255, 255, 255, 255]
      : dark
        ? [11, 15, 20, dim(b.routeId) ? 60 : 230]
        : [255, 255, 255, dim(b.routeId) ? 60 : 240];
  const size = (b: DrawnBus) => (b.id === selectedId ? 30 : routeId && !dim(b.routeId) ? 24 : 18);

  layers.push(
    new IconLayer<DrawnBus>({
      id: "bus-halo",
      data: buses,
      iconAtlas: BUS_ATLAS,
      iconMapping: BUS_MAPPING,
      getIcon: () => "halo",
      getPosition: (b) => [b.lon, b.lat],
      getAngle: (b) => 360 - b.bearing,
      getSize: (b) => size(b) * 1.18,
      sizeUnits: "pixels",
      billboard: false,
      getColor: haloColor,
      updateTriggers: { getPosition: nowMs, getAngle: nowMs, getColor: [selectedId, routeId, dark], getSize: [selectedId, routeId] },
    }),
    new IconLayer<DrawnBus>({
      id: "bus",
      data: buses,
      iconAtlas: BUS_ATLAS,
      iconMapping: BUS_MAPPING,
      getIcon: () => "bus",
      getPosition: (b) => [b.lon, b.lat],
      getAngle: (b) => 360 - b.bearing,
      getSize: size,
      sizeUnits: "pixels",
      billboard: false,
      getColor: busColor,
      pickable: true,
      autoHighlight: true,
      highlightColor: [255, 255, 255, 90],
      updateTriggers: { getPosition: nowMs, getAngle: nowMs, getColor: [routeId, buses], getSize: [selectedId, routeId] },
    }),
  );
  return layers;
}

/** Metro lines under everything else, stations as rings in their line's colour. Muted while
 * a bus route is selected so the route stays the thing you look at. */
function metroLayers(metro: MetroNetwork, dark: boolean, muted: boolean): Layer[] {
  const styles = lineStyles(metro.lines);
  const alpha = muted ? 90 : 230;
  return [
    new PathLayer<MetroLine>({
      id: "metro-casing",
      data: metro.lines,
      getPath: (l) => l.coords as [number, number][],
      getColor: dark ? [11, 15, 20, alpha] : [255, 255, 255, alpha],
      getWidth: 7,
      widthUnits: "pixels",
      capRounded: true,
      jointRounded: true,
      updateTriggers: { getColor: [dark, muted] },
    }),
    new PathLayer<MetroLine>({
      id: "metro-lines",
      data: metro.lines,
      getPath: (l) => l.coords as [number, number][],
      getColor: (l) => [...hexToRgb(l.color), alpha] as [number, number, number, number],
      getWidth: 4,
      widthUnits: "pixels",
      capRounded: true,
      jointRounded: true,
      pickable: true,
      updateTriggers: { getColor: [muted] },
    }),
    new ScatterplotLayer<MetroStation>({
      id: "metro-stations",
      data: metro.stations,
      getPosition: (s) => [s.lon, s.lat],
      getRadius: (s) => (s.is_interchange ? 6 : 4.5),
      radiusUnits: "pixels",
      getFillColor: dark ? [11, 15, 20, alpha] : [255, 255, 255, alpha],
      getLineColor: (s) => [...stationColor(s, styles, dark), alpha] as [number, number, number, number],
      lineWidthUnits: "pixels",
      getLineWidth: (s) => (s.is_interchange ? 3 : 2.5),
      stroked: true,
      pickable: true,
      updateTriggers: { getFillColor: [dark, muted], getLineColor: [dark, muted] },
    }),
  ];
}
