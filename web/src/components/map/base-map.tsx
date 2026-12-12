"use client";

/**
 * MapLibre basemap with deck.gl layers drawn on top (one WebGL overlay).
 *
 * Why MapboxOverlay instead of a separate <DeckGL> canvas: deck.gl renders into MapLibre's
 * own WebGL context, so camera moves stay perfectly in sync and the browser keeps one GL
 * context per map (phones limit how many they allow).
 */

import "maplibre-gl/dist/maplibre-gl.css";

import type { Layer, PickingInfo } from "@deck.gl/core";
import { MapboxOverlay, type MapboxOverlayProps } from "@deck.gl/mapbox";
import { setWorkerUrl } from "maplibre-gl";
import { forwardRef, type ReactNode } from "react";
import Map, {
  AttributionControl,
  NavigationControl,
  useControl,
  type MapRef,
  type ViewState,
} from "react-map-gl/maplibre";

import { useTheme } from "@/components/providers";
import { INITIAL_VIEW, MAP_STYLES } from "@/lib/config";

// The worker file is copied to public/ by scripts/copy-maplibre-worker.mjs.
setWorkerUrl("/vendor/maplibre-gl-worker.mjs");

export type Tooltip = { html: string; className?: string; style?: Record<string, string> } | null;

export function DeckOverlay(props: MapboxOverlayProps) {
  const overlay = useControl<MapboxOverlay>(() => new MapboxOverlay({ ...props, interleaved: false }));
  overlay.setProps(props);
  return null;
}

export const TOOLTIP_STYLE: Record<string, string> = {
  background: "var(--card)",
  color: "var(--fg)",
  border: "1px solid var(--border)",
  borderRadius: "8px",
  padding: "6px 8px",
  fontSize: "12px",
  fontFamily: "var(--font-sans)",
  boxShadow: "0 6px 20px rgb(0 0 0 / 0.3)",
  maxWidth: "260px",
};

export function tooltip(html: string): Tooltip {
  return { html, style: TOOLTIP_STYLE };
}

export function escapeHtml(s: string | null | undefined): string {
  return (s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
}

interface BaseMapProps {
  layers: Layer[];
  /** Start view; `bounds` (fitted on load) wins over longitude/latitude/zoom. */
  initialView?: Partial<ViewState> & {
    bounds?: [[number, number], [number, number]];
    fitBoundsOptions?: { padding?: number };
  };
  getTooltip?: (info: PickingInfo) => Tooltip;
  onClick?: (info: PickingInfo) => void;
  children?: ReactNode;
  className?: string;
  label: string;
}

export const BaseMap = forwardRef<MapRef, BaseMapProps>(function BaseMap(
  { layers, initialView, getTooltip, onClick, children, className, label },
  ref,
) {
  const { theme } = useTheme();
  return (
    <div className={className ?? "absolute inset-0"} role="region" aria-label={label}>
      <Map
        ref={ref}
        initialViewState={{ ...INITIAL_VIEW, ...initialView }}
        mapStyle={MAP_STYLES[theme]}
        attributionControl={false}
        dragRotate={false}
        touchPitch={false}
        maxPitch={0}
        minZoom={8}
        maxZoom={18}
        style={{ width: "100%", height: "100%" }}
        reuseMaps
      >
        <AttributionControl compact position="bottom-right" />
        <NavigationControl position="bottom-right" showCompass={false} />
        <DeckOverlay
          layers={layers}
          getTooltip={getTooltip ?? null}
          onClick={onClick}
          getCursor={({ isHovering }) => (isHovering ? "pointer" : "grab")}
        />
        {children}
      </Map>
    </div>
  );
});
