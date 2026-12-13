/**
 * Live feed state and smooth bus motion (pure functions, unit-tested).
 *
 * Why interpolate: the stream refreshes each bus about every 10 s. Jumping icons look broken,
 * so each bus glides from where it is drawn now to its new position over roughly the time
 * until the next update. The map trails reality by one update, which nobody can see, and
 * motion stays continuous at 60 fps.
 */

import type { Alert, Conditions, Vehicle } from "./api";

export type LiveConditions = Omit<Conditions, "enabled">;

export interface SnapshotFrame {
  type: "snapshot";
  vehicles: Vehicle[];
  alerts: Alert[];
  conditions: LiveConditions;
  server_time: string;
}

export interface UpdateFrame {
  type: "update";
  vehicles: Vehicle[];
  removed: string[];
  alerts: Alert[];
  conditions: LiveConditions;
  server_time: string;
}

export type LiveFrame = SnapshotFrame | UpdateFrame;

/** A bus as drawn: the latest report plus the motion segment being animated. */
export interface Track {
  v: Vehicle;
  fromLon: number;
  fromLat: number;
  fromBearing: number;
  startMs: number;
  durationMs: number;
  lastUpdateMs: number;
}

export interface LiveState {
  tracks: Map<string, Track>;
  alerts: Map<string, Alert>;
  conditions: LiveConditions | null;
  serverTime: string | null;
}

export const MAX_ALERTS = 300;
const DEFAULT_GLIDE_MS = 10_000;
const MIN_GLIDE_MS = 1_000;
const MAX_GLIDE_MS = 15_000;
/** Teleport instead of gliding across town (a bus restarting at its first stop). */
const TELEPORT_M = 2_000;

export function emptyState(): LiveState {
  return { tracks: new Map(), alerts: new Map(), conditions: null, serverTime: null };
}

function distanceM(lon1: number, lat1: number, lon2: number, lat2: number): number {
  const kx = 111_320 * Math.cos(((lat1 + lat2) / 2) * (Math.PI / 180));
  return Math.hypot((lon2 - lon1) * kx, (lat2 - lat1) * 110_540);
}

/** Where a track is drawn at `nowMs` (linear in position, shortest-arc in bearing). */
export function positionAt(t: Track, nowMs: number): { lon: number; lat: number; bearing: number } {
  const k = t.durationMs <= 0 ? 1 : Math.min(1, Math.max(0, (nowMs - t.startMs) / t.durationMs));
  const toBearing = t.v.bearing ?? t.fromBearing;
  return {
    lon: t.fromLon + (t.v.lon - t.fromLon) * k,
    lat: t.fromLat + (t.v.lat - t.fromLat) * k,
    bearing: lerpAngle(t.fromBearing, toBearing, k),
  };
}

export function lerpAngle(a: number, b: number, k: number): number {
  const d = ((((b - a) % 360) + 540) % 360) - 180; // -180..180, shortest way round
  return (a + d * k + 360) % 360;
}

function upsertTrack(tracks: Map<string, Track>, v: Vehicle, nowMs: number): void {
  const prev = tracks.get(v.vehicle_id);
  if (!prev) {
    tracks.set(v.vehicle_id, {
      v,
      fromLon: v.lon,
      fromLat: v.lat,
      fromBearing: v.bearing ?? 0,
      startMs: nowMs,
      durationMs: 0,
      lastUpdateMs: nowMs,
    });
    return;
  }
  const here = positionAt(prev, nowMs);
  const gap = nowMs - prev.lastUpdateMs;
  const glide = Math.min(MAX_GLIDE_MS, Math.max(MIN_GLIDE_MS, gap > 0 ? gap : DEFAULT_GLIDE_MS));
  const jump = distanceM(here.lon, here.lat, v.lon, v.lat) > TELEPORT_M;
  tracks.set(v.vehicle_id, {
    v,
    fromLon: jump ? v.lon : here.lon,
    fromLat: jump ? v.lat : here.lat,
    fromBearing: here.bearing,
    startMs: nowMs,
    durationMs: jump ? 0 : glide,
    lastUpdateMs: nowMs,
  });
}

function addAlerts(alerts: Map<string, Alert>, incoming: Alert[]): Alert[] {
  const fresh: Alert[] = [];
  for (const a of incoming) {
    if (!alerts.has(a.alert_id)) fresh.push(a);
    alerts.set(a.alert_id, a);
  }
  if (alerts.size > MAX_ALERTS) {
    const keep = [...alerts.values()]
      .sort((x, y) => y.event_ts.localeCompare(x.event_ts))
      .slice(0, MAX_ALERTS);
    alerts.clear();
    for (const a of keep) alerts.set(a.alert_id, a);
  }
  return fresh;
}

/**
 * Apply one WebSocket frame in place. Returns alerts seen for the first time in an update
 * (snapshot alerts are history, so they never raise toasts).
 */
export function applyFrame(state: LiveState, frame: LiveFrame, nowMs: number): Alert[] {
  state.conditions = frame.conditions;
  state.serverTime = frame.server_time;
  if (frame.type === "snapshot") {
    const keep = new Set(frame.vehicles.map((v) => v.vehicle_id));
    for (const id of [...state.tracks.keys()]) if (!keep.has(id)) state.tracks.delete(id);
    for (const v of frame.vehicles) upsertTrack(state.tracks, v, nowMs);
    addAlerts(state.alerts, frame.alerts);
    return [];
  }
  for (const id of frame.removed) state.tracks.delete(id);
  for (const v of frame.vehicles) upsertTrack(state.tracks, v, nowMs);
  return addAlerts(state.alerts, frame.alerts);
}

/** Latest simulated time seen on any bus (the dashboard's "now"). */
export function simTime(state: LiveState): string | null {
  let best: string | null = null;
  for (const t of state.tracks.values()) if (!best || t.v.event_ts > best) best = t.v.event_ts;
  return best;
}

export function sortedAlerts(state: LiveState): Alert[] {
  return [...state.alerts.values()].sort((a, b) => b.event_ts.localeCompare(a.event_ts));
}

/**
 * Simulation speed seen in the data: simulated time elapsed / real time elapsed.
 * The topic only knows speed-ups set through the API; this also catches a simulator started
 * with --speedup. Rounded to a readable value; null until 15 s of samples exist.
 */
const SPEED_PRESETS = [1, 2, 5, 10, 20, 30, 60, 120];

export function estimateSpeedup(samples: { real: number; sim: number }[]): number | null {
  if (samples.length < 2) return null;
  const a = samples[0];
  const b = samples[samples.length - 1];
  const realS = (b.real - a.real) / 1000;
  if (realS < 15) return null;
  const x = (b.sim - a.sim) / 1000 / realS;
  if (!Number.isFinite(x) || x <= 0) return null;
  // Stream batches make the clock jumpy; snap to the preset the simulator most likely runs at.
  const preset = SPEED_PRESETS.find((p) => Math.abs(x - p) / p <= 0.35);
  if (preset !== undefined) return preset;
  return x < 2 ? Math.round(x * 10) / 10 : Math.round(x);
}
