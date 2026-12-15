/** Helpers for drawing Namma Metro lines and stations. */

import type { MetroLine, MetroStation } from "@/lib/api";
import type { RGB } from "@/lib/format";

/** Fallback when the feed has no colour for a line. */
const NEUTRAL: RGB = [140, 150, 160];

/** "#8C2877" -> [140, 40, 119]; anything else -> the neutral grey. */
export function hexToRgb(hex: string | null | undefined): RGB {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex?.trim() ?? "");
  if (!m) return NEUTRAL;
  const n = parseInt(m[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

/** route_id -> colour and display name, for station dots and legends. */
export function lineStyles(lines: MetroLine[]): Map<string, { color: RGB; name: string }> {
  return new Map(lines.map((l) => [l.route_id, { color: hexToRgb(l.color), name: l.line_name }]));
}

/** The colour a station is drawn in: its line's, or white-ish for an interchange. */
export function stationColor(station: MetroStation, styles: Map<string, { color: RGB }>, dark: boolean): RGB {
  if (station.lines.length !== 1) return dark ? [235, 240, 245] : [30, 35, 40];
  return styles.get(station.lines[0])?.color ?? NEUTRAL;
}

/** "Purple · Green" for a station's lines, in the order the API lists lines. */
export function lineLabel(station: MetroStation, styles: Map<string, { name: string }>): string {
  return station.lines.map((id) => styles.get(id)?.name ?? id).join(" · ");
}
