/**
 * Formatting and colour scales shared by every page.
 *
 * Why one module: the delay colour of a bus on the map, in the drawer and in a chart must be
 * the same colour, so the scale is defined once here (and unit-tested).
 */

export type RGB = [number, number, number];

/** Spec palette: accent green, amber, red. */
export const COLORS = {
  green: [43, 182, 115] as RGB, // #2BB673
  amber: [245, 165, 36] as RGB, // #F5A524
  red: [229, 72, 77] as RGB, // #E5484D
  blue: [77, 163, 255] as RGB, // early buses
  grey: [138, 148, 158] as RGB,
};

/** On time = between 1 minute early and 5 minutes late (same rule as the API). */
export const ON_TIME_EARLY_S = -60;
export const ON_TIME_LATE_S = 300;
const LATE_RED_S = 900;

function mix(a: RGB, b: RGB, t: number): RGB {
  const k = Math.min(1, Math.max(0, t));
  return [
    Math.round(a[0] + (b[0] - a[0]) * k),
    Math.round(a[1] + (b[1] - a[1]) * k),
    Math.round(a[2] + (b[2] - a[2]) * k),
  ];
}

/**
 * Delay scale green -> amber -> red. Positive = late (seconds).
 * Up to 2 min late is fully green, 5 min is amber, 15 min or more is red; early is blue-ish.
 */
export function delayColor(delayS: number | null | undefined): RGB {
  if (delayS === null || delayS === undefined || Number.isNaN(delayS)) return COLORS.grey;
  if (delayS < ON_TIME_EARLY_S) return mix(COLORS.green, COLORS.blue, (-delayS - 60) / 240);
  if (delayS <= 120) return COLORS.green;
  if (delayS <= ON_TIME_LATE_S) return mix(COLORS.green, COLORS.amber, (delayS - 120) / 180);
  return mix(COLORS.amber, COLORS.red, (delayS - ON_TIME_LATE_S) / (LATE_RED_S - ON_TIME_LATE_S));
}

/** Speed scale for congestion: red at a crawl, amber around 15 km/h, green from 25 km/h. */
export function speedColor(kmph: number | null | undefined): RGB {
  if (kmph === null || kmph === undefined || Number.isNaN(kmph)) return COLORS.grey;
  if (kmph <= 8) return COLORS.red;
  if (kmph <= 15) return mix(COLORS.red, COLORS.amber, (kmph - 8) / 7);
  if (kmph <= 25) return mix(COLORS.amber, COLORS.green, (kmph - 15) / 10);
  return COLORS.green;
}

/** Comma syntax on purpose: ECharts does not parse the space-separated CSS Color 4 form. */
export function rgbCss([r, g, b]: RGB, alpha = 1): string {
  return alpha === 1 ? `rgb(${r}, ${g}, ${b})` : `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

export function isOnTime(delayS: number | null | undefined): boolean {
  return delayS !== null && delayS !== undefined && delayS >= ON_TIME_EARLY_S && delayS <= ON_TIME_LATE_S;
}

/** "+4 min late", "1 min early", "on time". */
export function formatDelay(delayS: number | null | undefined): string {
  if (delayS === null || delayS === undefined) return "no schedule";
  const min = Math.round(Math.abs(delayS) / 60);
  if (min === 0) return "on time";
  return delayS > 0 ? `${min} min late` : `${min} min early`;
}

/** Time until arrival: "now", "1 min", "12 min", "1 h 05 min". */
export function formatEta(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "–";
  if (seconds < 45) return "now";
  const min = Math.max(1, Math.round(seconds / 60));
  if (min < 60) return `${min} min`;
  return `${Math.floor(min / 60)} h ${String(min % 60).padStart(2, "0")} min`;
}

/** Signed compact minutes for tables and KPI tiles: "+7.5 min". */
export function formatMinutes(seconds: number | null | undefined, digits = 1): string {
  if (seconds === null || seconds === undefined) return "–";
  const m = seconds / 60;
  const sign = m > 0 ? "+" : m < 0 ? "−" : "";
  return `${sign}${Math.abs(m).toFixed(digits)} min`;
}

const IST_TIME = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});
const IST_SHORT = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});
const IST_DAY = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata",
  day: "numeric",
  month: "short",
});

/** 24-hour IST clock time, e.g. "09:42:05" (or "09:42" with seconds=false). */
export function formatIST(value: string | number | Date | null | undefined, seconds = true): string {
  if (value === null || value === undefined) return "–";
  const d = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(d.getTime())) return "–";
  return (seconds ? IST_TIME : IST_SHORT).format(d);
}

export function formatISTDay(value: string | number | Date): string {
  return IST_DAY.format(value instanceof Date ? value : new Date(value));
}

/** "12 s ago", "4 min ago", "3 h ago". */
export function formatAge(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "never";
  if (seconds < 60) return `${Math.max(0, Math.round(seconds))} s ago`;
  if (seconds < 3600) return `${Math.round(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)} h ago`;
  return `${Math.round(seconds / 86400)} d ago`;
}

export function formatNumber(n: number | null | undefined, digits = 0): string {
  if (n === null || n === undefined) return "–";
  return n.toLocaleString("en-IN", { maximumFractionDigits: digits, minimumFractionDigits: digits });
}

const OCCUPANCY: Record<string, string> = {
  EMPTY: "Empty",
  MANY_SEATS_AVAILABLE: "Many seats",
  FEW_SEATS_AVAILABLE: "Few seats",
  STANDING_ROOM_ONLY: "Standing room",
  CRUSHED_STANDING_ROOM_ONLY: "Crowded",
  FULL: "Full",
};

export function formatOccupancy(code: string | null | undefined): string {
  if (!code) return "Unknown";
  return OCCUPANCY[code] ?? code.toLowerCase().replaceAll("_", " ");
}

export const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"] as const;

/** IST weekday (1 = Monday ... 7 = Sunday) and hour for a date, matching the gold marts. */
export function istWeekdayHour(d: Date): { weekday: number; hour: number } {
  const ist = new Date(d.getTime() + 5.5 * 3600 * 1000);
  const js = ist.getUTCDay(); // 0 = Sunday
  return { weekday: js === 0 ? 7 : js, hour: ist.getUTCHours() };
}
