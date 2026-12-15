import { describe, expect, it } from "vitest";

import type { MetroLine, MetroStation } from "@/lib/api";
import { hexToRgb, lineLabel, lineStyles, stationColor } from "@/lib/metro";

const line = (route_id: string, line_name: string, color: string | null): MetroLine => ({
  route_id,
  line_name,
  color,
  route_long_name: null,
  weekday_trips: 1,
  stations: 2,
  length_km: 1,
  coords: [],
});

const station = (lines: string[]): MetroStation =>
  ({ station_id: "S", station_name: "S", lines, is_interchange: lines.length > 1 }) as MetroStation;

describe("hexToRgb", () => {
  it("parses #RRGGBB with or without the hash", () => {
    expect(hexToRgb("#8C2877")).toEqual([140, 40, 119]);
    expect(hexToRgb("009933")).toEqual([0, 153, 51]);
  });

  it("falls back to grey for missing or bad colours", () => {
    expect(hexToRgb(null)).toEqual([140, 150, 160]);
    expect(hexToRgb("#abc")).toEqual([140, 150, 160]);
  });
});

describe("station styling", () => {
  const styles = lineStyles([line("PURPLE", "Purple", "#8C2877"), line("GREEN", "Green", "#009933")]);

  it("uses the line colour for a single-line station", () => {
    expect(stationColor(station(["GREEN"]), styles, true)).toEqual([0, 153, 51]);
  });

  it("draws interchanges neutral, light on dark maps and dark on light ones", () => {
    expect(stationColor(station(["GREEN", "PURPLE"]), styles, true)).toEqual([235, 240, 245]);
    expect(stationColor(station(["GREEN", "PURPLE"]), styles, false)).toEqual([30, 35, 40]);
  });

  it("names a station's lines, keeping unknown ids", () => {
    expect(lineLabel(station(["GREEN", "PURPLE", "BLUE"]), styles)).toBe("Green · Purple · BLUE");
  });
});
