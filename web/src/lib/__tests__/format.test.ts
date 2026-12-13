import { describe, expect, it } from "vitest";

import {
  COLORS,
  delayColor,
  rgbCss,
  formatAge,
  formatDelay,
  formatEta,
  formatIST,
  formatMinutes,
  isOnTime,
  istWeekdayHour,
  speedColor,
} from "../format";

describe("delayColor", () => {
  it("is green when on time and red when very late", () => {
    expect(delayColor(0)).toEqual(COLORS.green);
    expect(delayColor(120)).toEqual(COLORS.green);
    expect(delayColor(300)).toEqual(COLORS.amber);
    expect(delayColor(900)).toEqual(COLORS.red);
    expect(delayColor(5000)).toEqual(COLORS.red);
  });
  it("blends between stops of the scale", () => {
    const mid = delayColor(600);
    expect(mid[0]).toBeGreaterThanOrEqual(COLORS.red[0]);
    expect(mid[1]).toBeLessThan(COLORS.amber[1]);
    expect(mid[1]).toBeGreaterThan(COLORS.red[1]);
  });
  it("greys out buses without a schedule", () => {
    expect(delayColor(null)).toEqual(COLORS.grey);
    expect(delayColor(undefined)).toEqual(COLORS.grey);
  });
});

describe("speedColor", () => {
  it("goes red to green with speed", () => {
    expect(speedColor(5)).toEqual(COLORS.red);
    expect(speedColor(15)).toEqual(COLORS.amber);
    expect(speedColor(40)).toEqual(COLORS.green);
  });
});

describe("on-time rule", () => {
  it("matches the API: 1 min early to 5 min late", () => {
    expect(isOnTime(-60)).toBe(true);
    expect(isOnTime(-61)).toBe(false);
    expect(isOnTime(300)).toBe(true);
    expect(isOnTime(301)).toBe(false);
    expect(isOnTime(null)).toBe(false);
  });
});

describe("text formatting", () => {
  it("formats delays in words", () => {
    expect(formatDelay(20)).toBe("on time");
    expect(formatDelay(420)).toBe("7 min late");
    expect(formatDelay(-120)).toBe("2 min early");
    expect(formatDelay(null)).toBe("no schedule");
  });
  it("formats signed minutes", () => {
    expect(formatMinutes(450)).toBe("+7.5 min");
    expect(formatMinutes(-90)).toBe("−1.5 min");
    expect(formatMinutes(null)).toBe("–");
  });
  it("shows IST wall time", () => {
    expect(formatIST("2025-12-08T03:30:00Z")).toBe("09:00:00");
    expect(formatIST("2025-12-08T03:30:00Z", false)).toBe("09:00");
    expect(formatIST(null)).toBe("–");
  });
  it("formats ages", () => {
    expect(formatAge(12)).toBe("12 s ago");
    expect(formatAge(600)).toBe("10 min ago");
    expect(formatAge(7200)).toBe("2 h ago");
    expect(formatAge(null)).toBe("never");
  });
});

describe("istWeekdayHour", () => {
  it("uses the IST calendar like the gold marts (1 = Monday)", () => {
    // Sunday 7 Dec 2025 20:00 UTC is Monday 8 Dec 01:30 IST
    expect(istWeekdayHour(new Date("2025-12-07T20:00:00Z"))).toEqual({ weekday: 1, hour: 1 });
    // Sunday 7 Dec 2025 10:00 UTC is Sunday 15:30 IST
    expect(istWeekdayHour(new Date("2025-12-07T10:00:00Z"))).toEqual({ weekday: 7, hour: 15 });
  });
});

describe("rgbCss", () => {
  it("uses the comma syntax ECharts understands", () => {
    expect(rgbCss([1, 2, 3])).toBe("rgb(1, 2, 3)");
    expect(rgbCss([1, 2, 3], 0.5)).toBe("rgba(1, 2, 3, 0.5)");
  });
});

describe("formatEta", () => {
  it("rounds to minutes and says now when the bus is about to arrive", () => {
    expect(formatEta(20)).toBe("now");
    expect(formatEta(50)).toBe("1 min");
    expect(formatEta(12.4 * 60)).toBe("12 min");
    expect(formatEta(65 * 60)).toBe("1 h 05 min");
    expect(formatEta(null)).toBe("–");
  });
});
