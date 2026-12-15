/**
 * Typed API client and React Query hooks.
 *
 * Types come from `api-schema.ts`, generated from the FastAPI OpenAPI schema
 * (`npm run gen:api`), so a renamed field fails the TypeScript build instead of the page.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import type { components } from "./api-schema";
import { apiBase } from "./config";

type S = components["schemas"];
export type Vehicle = S["Vehicle"];
export type Alert = S["Alert"];
export type AlertType = Alert["alert_type"];
export type RouteSummary = S["RouteSummary"];
export type RouteDetail = S["RouteDetail"];
export type RouteDirection = S["RouteDirection"];
export type RouteStop = S["RouteStop"];
export type RouteHeadways = S["RouteHeadways"];
export type NetworkSummary = S["NetworkSummary"];
export type NetworkStats = S["NetworkStats"];
export type StopFrequency = S["StopFrequency"];
export type WardCoverage = S["WardCoverage"];
export type WardFeature = S["WardFeature"];
export type WardProperties = S["WardProperties"];
export type MetroNetwork = S["MetroNetwork"];
export type MetroLine = S["MetroLine"];
export type MetroStation = S["MetroStation"];
export type CorridorInfo = S["CorridorInfo"];
export type CorridorHeatmap = S["CorridorHeatmap"];
export type CorridorSpeed = S["CorridorSpeed"];
export type PipelineStatus = S["PipelineStatus"];
export type Health = S["Health"];
export type Conditions = S["Conditions"];
export type BreakdownRequest = S["BreakdownRequest"];
export type VehicleEta = S["VehicleEta"];
export type EtaStop = S["EtaStop"];
export type EtaModelInfo = S["EtaModelInfo"];

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

type Params = Record<string, string | number | boolean | null | undefined>;

export async function apiGet<T>(path: string, params?: Params, signal?: AbortSignal): Promise<T> {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params ?? {})) {
    if (v !== null && v !== undefined && v !== "") qs.set(k, String(v));
  }
  const url = `${apiBase()}${path}${qs.size ? `?${qs}` : ""}`;
  const res = await fetch(url, { signal });
  if (!res.ok) throw new ApiError(res.status, await errorText(res));
  return (await res.json()) as T;
}

async function apiSend<T>(method: "PUT" | "POST", path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${apiBase()}${path}`, {
    method,
    headers: { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) throw new ApiError(res.status, await errorText(res));
  return (await res.json()) as T;
}

async function errorText(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown };
    if (typeof body.detail === "string") return body.detail;
    return JSON.stringify(body.detail ?? body);
  } catch {
    return res.statusText || `HTTP ${res.status}`;
  }
}

// ------------------------------------------------------------------ queries
const MIN = 60_000;

export function useNetworkSummary() {
  return useQuery({
    queryKey: ["network-summary"],
    queryFn: ({ signal }) => apiGet<NetworkSummary>("/network/summary", undefined, signal),
    refetchInterval: 10_000,
  });
}

export function useRouteSearch(search: string, limit = 8) {
  const term = search.trim();
  return useQuery({
    queryKey: ["routes", term, limit],
    queryFn: ({ signal }) => apiGet<RouteSummary[]>("/routes", { search: term, limit }, signal),
    staleTime: 10 * MIN,
    placeholderData: (prev) => prev,
  });
}

export function useRoute(routeId: string | null | undefined) {
  return useQuery({
    queryKey: ["route", routeId],
    queryFn: ({ signal }) =>
      apiGet<RouteDetail>(`/routes/${encodeURIComponent(routeId ?? "")}`, undefined, signal),
    enabled: !!routeId,
    staleTime: 30 * MIN,
  });
}

export function useRouteHeadways(routeId: string | null | undefined) {
  return useQuery({
    queryKey: ["route-headways", routeId],
    queryFn: ({ signal }) =>
      apiGet<RouteHeadways>(
        `/routes/${encodeURIComponent(routeId ?? "")}/headways`,
        undefined,
        signal,
      ),
    enabled: !!routeId,
    staleTime: 5 * MIN,
  });
}

/** Predicted arrivals at the bus's next stops (XGBoost model, or timetable before one exists). */
export function useVehicleEta(vehicleId: string | null | undefined, limit = 5) {
  return useQuery({
    queryKey: ["vehicle-eta", vehicleId, limit],
    queryFn: ({ signal }) =>
      apiGet<VehicleEta>(`/vehicles/${encodeURIComponent(vehicleId ?? "")}/eta`, { limit }, signal),
    enabled: !!vehicleId,
    refetchInterval: 10_000,
    retry: false,
  });
}

/** The published ETA model's test-set report; null before a model exists. */
export function useEtaModel() {
  return useQuery({
    queryKey: ["eta-model"],
    queryFn: async ({ signal }) => {
      const res = await fetch(`${apiBase()}/models/eta`, { signal });
      if (res.status === 404) return null;
      if (!res.ok) throw new Error(`GET /models/eta: ${res.status}`);
      return (await res.json()) as EtaModelInfo;
    },
    staleTime: 5 * MIN,
  });
}

export function useRouteVehicles(routeId: string | null | undefined) {
  return useQuery({
    queryKey: ["route-vehicles", routeId],
    queryFn: ({ signal }) => apiGet<Vehicle[]>("/vehicles/live", { route_id: routeId }, signal),
    enabled: !!routeId,
    refetchInterval: 10_000,
  });
}

export function useAlerts(params: { type?: AlertType | null; routeId?: string | null; limit?: number }) {
  return useQuery({
    queryKey: ["alerts", params.type ?? null, params.routeId ?? null, params.limit ?? 200],
    queryFn: ({ signal }) =>
      apiGet<Alert[]>(
        "/alerts",
        { type: params.type, route_id: params.routeId, limit: params.limit ?? 200 },
        signal,
      ),
    refetchInterval: 15_000,
  });
}

export function useCorridors() {
  return useQuery({
    queryKey: ["corridors"],
    queryFn: ({ signal }) => apiGet<CorridorInfo[]>("/corridors", undefined, signal),
    staleTime: 60 * MIN,
  });
}

export function useCorridorHeatmap(corridorId: string | null) {
  return useQuery({
    queryKey: ["corridor-heatmap", corridorId],
    queryFn: ({ signal }) =>
      apiGet<CorridorHeatmap>(`/corridors/${corridorId}/heatmap`, undefined, signal),
    enabled: !!corridorId,
    staleTime: 5 * MIN,
  });
}

export function useCorridorSpeed(params: {
  corridor?: string | null;
  hour?: number | null;
  weekday?: number | null;
  geometry?: boolean;
  enabled?: boolean;
}) {
  return useQuery({
    queryKey: ["corridor-speed", params.corridor ?? null, params.hour ?? null, params.weekday ?? null],
    queryFn: ({ signal }) =>
      apiGet<CorridorSpeed>(
        "/corridors/speed",
        {
          corridor: params.corridor,
          hour: params.hour,
          weekday: params.weekday,
          geometry: params.geometry ?? false,
        },
        signal,
      ),
    enabled: params.enabled ?? true,
    staleTime: 5 * MIN,
  });
}

export function usePipelineStatus() {
  return useQuery({
    queryKey: ["pipeline"],
    queryFn: ({ signal }) => apiGet<PipelineStatus>("/pipeline/status", undefined, signal),
    refetchInterval: 10_000,
  });
}

export function useHealth() {
  return useQuery({
    queryKey: ["health"],
    queryFn: async ({ signal }) => {
      // /health answers 503 with a body when Postgres is down; show that body, not an error.
      const res = await fetch(`${apiBase()}/health`, { signal });
      return (await res.json()) as Health;
    },
    refetchInterval: 15_000,
  });
}

export function useNetworkStats() {
  return useQuery({
    queryKey: ["network-stats"],
    queryFn: ({ signal }) => apiGet<NetworkStats>("/network/stats", undefined, signal),
    staleTime: 30 * MIN,
  });
}

export function useStopFrequency() {
  return useQuery({
    queryKey: ["stop-frequency"],
    queryFn: ({ signal }) => apiGet<StopFrequency>("/stops/frequency", undefined, signal),
    staleTime: 30 * MIN,
  });
}

/** Ward coverage; null until `make wards` has run (the API answers 404). */
export function useWardCoverage() {
  return useQuery({
    queryKey: ["ward-coverage"],
    queryFn: async ({ signal }) => {
      const res = await fetch(`${apiBase()}/network/wards`, { signal });
      if (res.status === 404) return null;
      if (!res.ok) throw new Error(`GET /network/wards: ${res.status}`);
      return (await res.json()) as WardCoverage;
    },
    staleTime: 30 * MIN,
  });
}

/** Namma Metro lines and stations with bus access; null until `make metro` has run. */
export function useMetroNetwork(enabled = true) {
  return useQuery({
    queryKey: ["metro-network"],
    queryFn: async ({ signal }) => {
      const res = await fetch(`${apiBase()}/network/metro`, { signal });
      if (res.status === 404) return null;
      if (!res.ok) throw new Error(`GET /network/metro: ${res.status}`);
      return (await res.json()) as MetroNetwork;
    },
    staleTime: 30 * MIN,
    enabled,
  });
}

// ------------------------------------------------------------------ what-if
export function useConditions() {
  return useQuery({
    queryKey: ["conditions"],
    queryFn: ({ signal }) => apiGet<Conditions>("/whatif", undefined, signal),
    staleTime: 60_000,
  });
}

export function useWhatIf() {
  const qc = useQueryClient();
  const done = () => qc.invalidateQueries({ queryKey: ["conditions"] });
  return {
    rain: useMutation({
      mutationFn: (mm: number) => apiSend<Conditions>("PUT", "/whatif/rain", { rain_mm_per_h: mm }),
      onSuccess: done,
    }),
    speedup: useMutation({
      mutationFn: (x: number) => apiSend<Conditions>("PUT", "/whatif/speedup", { speedup: x }),
      onSuccess: done,
    }),
    paused: useMutation({
      mutationFn: (p: boolean) => apiSend<Conditions>("PUT", "/whatif/paused", { paused: p }),
      onSuccess: done,
    }),
    breakdown: useMutation({
      mutationFn: (req: BreakdownRequest) => apiSend<unknown>("POST", "/whatif/breakdown", req),
      onSuccess: done,
    }),
    reset: useMutation({
      mutationFn: () => apiSend<Conditions>("POST", "/whatif/reset"),
      onSuccess: done,
    }),
  };
}
