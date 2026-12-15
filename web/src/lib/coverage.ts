/** Colour and ranking helpers for the ward coverage choropleth. */

import { COLORS, type RGB } from "@/lib/format";

/** 0 (worst served) to 1 (best served): red, amber, green. */
export function coverageColor(t: number): RGB {
  const stops: [number, RGB][] = [
    [0, COLORS.red],
    [0.5, COLORS.amber],
    [1, COLORS.green],
  ];
  const x = Math.min(1, Math.max(0, t));
  for (let i = 1; i < stops.length; i++) {
    const [t1, c1] = stops[i];
    const [t0, c0] = stops[i - 1];
    if (x <= t1) {
      const k = (x - t0) / (t1 - t0);
      return [0, 1, 2].map((j) => Math.round(c0[j] + (c1[j] - c0[j]) * k)) as RGB;
    }
  }
  return COLORS.green;
}

/** Percentile rank of each ward's value (ties share the lower rank), 0..1. */
export function percentileRanks(values: number[]): number[] {
  const sorted = [...values].sort((a, b) => a - b);
  const n = Math.max(1, sorted.length - 1);
  return values.map((v) => {
    let lo = 0;
    let hi = sorted.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (sorted[mid] < v) lo = mid + 1;
      else hi = mid;
    }
    return lo / n;
  });
}
