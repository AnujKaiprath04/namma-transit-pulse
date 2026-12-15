import { describe, expect, it } from "vitest";

import { coverageColor, percentileRanks } from "@/lib/coverage";
import { COLORS } from "@/lib/format";

describe("coverageColor", () => {
  it("runs red, amber, green", () => {
    expect(coverageColor(0)).toEqual(COLORS.red);
    expect(coverageColor(0.5)).toEqual(COLORS.amber);
    expect(coverageColor(1)).toEqual(COLORS.green);
  });

  it("clamps values outside 0..1", () => {
    expect(coverageColor(-3)).toEqual(COLORS.red);
    expect(coverageColor(7)).toEqual(COLORS.green);
  });

  it("blends between stops", () => {
    const c = coverageColor(0.25);
    for (let j = 0; j < 3; j++) {
      const lo = Math.min(COLORS.red[j], COLORS.amber[j]);
      const hi = Math.max(COLORS.red[j], COLORS.amber[j]);
      expect(c[j]).toBeGreaterThanOrEqual(lo);
      expect(c[j]).toBeLessThanOrEqual(hi);
    }
  });
});

describe("percentileRanks", () => {
  it("maps the smallest to 0 and the largest to 1", () => {
    expect(percentileRanks([30, 10, 20])).toEqual([1, 0, 0.5]);
  });

  it("gives ties the lower rank", () => {
    expect(percentileRanks([5, 5, 9])).toEqual([0, 0, 1]);
  });

  it("handles empty and single inputs", () => {
    expect(percentileRanks([])).toEqual([]);
    expect(percentileRanks([4])).toEqual([0]);
  });
});
