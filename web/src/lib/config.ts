/**
 * Where the browser finds the API and the basemap.
 *
 * Why a runtime fallback: NEXT_PUBLIC_* values are baked in at build time. Leaving
 * NEXT_PUBLIC_API_URL empty makes the dashboard call the same host on port 8000, so one image
 * works on a laptop and on the EC2 demo box without a rebuild.
 */

const API_PORT = process.env.NEXT_PUBLIC_API_PORT || "8000";

export function apiBase(): string {
  const configured = process.env.NEXT_PUBLIC_API_URL;
  if (configured) return configured.replace(/\/$/, "");
  if (typeof window === "undefined") return `http://localhost:${API_PORT}`;
  return `${window.location.protocol}//${window.location.hostname}:${API_PORT}`;
}

export function wsUrl(path = "/ws/live"): string {
  const base = apiBase();
  if (base.startsWith("/")) {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    return `${proto}//${window.location.host}${base}${path}`;
  }
  return base.replace(/^http/, "ws") + path;
}

/** Free, key-less vector basemaps (CARTO; attribution is shown on the map). */
export const MAP_STYLES = {
  dark:
    process.env.NEXT_PUBLIC_MAP_STYLE_DARK ||
    "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json",
  light:
    process.env.NEXT_PUBLIC_MAP_STYLE_LIGHT ||
    "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json",
} as const;

export const REPO_URL = "https://github.com/AnujKaiprath04/namma-transit-pulse";

/** Bengaluru, framed to show the core city. */
export const INITIAL_VIEW = { longitude: 77.5946, latitude: 12.9716, zoom: 11.2, pitch: 0, bearing: 0 };
