import { describe, expect, it } from "vitest";

import type { Alert, Vehicle } from "../api";
import {
  applyFrame,
  estimateSpeedup,
  emptyState,
  lerpAngle,
  positionAt,
  simTime,
  sortedAlerts,
  type LiveConditions,
} from "../live";

const conditions: LiveConditions = {
  rain_mm_per_h: 0,
  speedup: 10,
  paused: false,
  last_breakdown: null,
  updated_at: null,
};

function bus(id: string, lon: number, lat: number, ts: string, bearing = 0): Vehicle {
  return {
    vehicle_id: id,
    trip_id: "t",
    route_id: "r",
    route_short_name: "500-D",
    direction_id: 0,
    lat,
    lon,
    bearing,
    speed_kmph: 20,
    current_stop_sequence: 3,
    current_status: "IN_TRANSIT_TO",
    occupancy_status: null,
    schedule_deviation_s: 60,
    event_ts: ts,
  };
}

function alert(id: string, ts: string): Alert {
  return {
    alert_id: id,
    alert_type: "bunching",
    severity: "warning",
    route_id: "r",
    route_short_name: "500-D",
    vehicle_ids: ["a", "b"],
    lat: 12.9,
    lon: 77.6,
    details: {},
    event_ts: ts,
    created_at: ts,
  };
}

const snapshot = (vehicles: Vehicle[], alerts: Alert[] = []) =>
  ({ type: "snapshot", vehicles, alerts, conditions, server_time: "x" }) as const;
const update = (vehicles: Vehicle[], removed: string[] = [], alerts: Alert[] = []) =>
  ({ type: "update", vehicles, removed, alerts, conditions, server_time: "x" }) as const;

describe("applyFrame", () => {
  it("places buses from a snapshot without animating", () => {
    const s = emptyState();
    applyFrame(s, snapshot([bus("a", 77.6, 12.9, "2025-01-01T00:00:00Z")]), 1000);
    expect(positionAt(s.tracks.get("a")!, 1000)).toMatchObject({ lon: 77.6, lat: 12.9 });
  });

  it("glides to the new position over the gap between updates", () => {
    const s = emptyState();
    applyFrame(s, snapshot([bus("a", 77.6, 12.9, "t0")]), 0);
    applyFrame(s, update([bus("a", 77.61, 12.9, "t1")]), 10_000);
    const t = s.tracks.get("a")!;
    expect(positionAt(t, 10_000).lon).toBeCloseTo(77.6);
    expect(positionAt(t, 15_000).lon).toBeCloseTo(77.605);
    expect(positionAt(t, 25_000).lon).toBeCloseTo(77.61);
  });

  it("starts the next glide from where the bus is drawn, not where it was reported", () => {
    const s = emptyState();
    applyFrame(s, snapshot([bus("a", 77.6, 12.9, "t0")]), 0);
    applyFrame(s, update([bus("a", 77.61, 12.9, "t1")]), 10_000);
    applyFrame(s, update([bus("a", 77.62, 12.9, "t2")]), 15_000); // halfway through
    expect(s.tracks.get("a")!.fromLon).toBeCloseTo(77.605);
  });

  it("teleports instead of gliding across town", () => {
    const s = emptyState();
    applyFrame(s, snapshot([bus("a", 77.6, 12.9, "t0")]), 0);
    applyFrame(s, update([bus("a", 77.7, 12.9, "t1")]), 10_000);
    expect(positionAt(s.tracks.get("a")!, 10_000).lon).toBeCloseTo(77.7);
  });

  it("removes buses and keeps the latest sim time", () => {
    const s = emptyState();
    applyFrame(s, snapshot([bus("a", 77.6, 12.9, "2025-01-01T00:00:10Z"), bus("b", 77.6, 12.9, "2025-01-01T00:00:20Z")]), 0);
    expect(simTime(s)).toBe("2025-01-01T00:00:20Z");
    applyFrame(s, update([], ["b"]), 1);
    expect([...s.tracks.keys()]).toEqual(["a"]);
  });

  it("a new snapshot drops buses it does not list (after a reconnect)", () => {
    const s = emptyState();
    applyFrame(s, snapshot([bus("a", 77.6, 12.9, "t"), bus("b", 77.6, 12.9, "t")]), 0);
    applyFrame(s, snapshot([bus("b", 77.6, 12.9, "t")]), 1);
    expect([...s.tracks.keys()]).toEqual(["b"]);
  });

  it("reports only first-seen alerts from updates, never from snapshots", () => {
    const s = emptyState();
    expect(applyFrame(s, snapshot([], [alert("x", "2025-01-01T00:00:00Z")]), 0)).toEqual([]);
    const fresh = applyFrame(s, update([], [], [alert("x", "2025-01-01T00:01:00Z"), alert("y", "2025-01-01T00:02:00Z")]), 1);
    expect(fresh.map((a) => a.alert_id)).toEqual(["y"]);
    expect(sortedAlerts(s).map((a) => a.alert_id)).toEqual(["y", "x"]);
  });
});

describe("lerpAngle", () => {
  it("turns the short way round", () => {
    expect(lerpAngle(350, 10, 0.5)).toBeCloseTo(0);
    expect(lerpAngle(10, 350, 0.5)).toBeCloseTo(0);
    expect(lerpAngle(90, 180, 0.5)).toBeCloseTo(135);
  });
});

describe("estimateSpeedup", () => {
  it("needs 15 s of samples", () => {
    expect(estimateSpeedup([{ real: 0, sim: 0 }, { real: 5_000, sim: 50_000 }])).toBeNull();
  });
  it("divides simulated by real time", () => {
    expect(estimateSpeedup([{ real: 0, sim: 0 }, { real: 20_000, sim: 201_000 }])).toBe(10);
    expect(estimateSpeedup([{ real: 0, sim: 0 }, { real: 30_000, sim: 30_000 }])).toBe(1);
    // jumpy batches: 13x observed snaps to the 10x preset
    expect(estimateSpeedup([{ real: 0, sim: 0 }, { real: 20_000, sim: 260_000 }])).toBe(10);
  });
  it("is null when the clock stands still (paused)", () => {
    expect(estimateSpeedup([{ real: 0, sim: 5 }, { real: 30_000, sim: 5 }])).toBeNull();
  });
});
