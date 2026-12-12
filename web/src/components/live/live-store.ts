/**
 * One WebSocket to /ws/live for the whole app, shared by every page.
 *
 * Why a store outside React state: the map redraws 60 times a second from the tracks, and
 * putting 300 buses into React state on every frame would re-render the whole tree. React
 * components subscribe to a version number that changes once per WebSocket frame instead.
 */

import type { Alert } from "@/lib/api";
import { wsUrl } from "@/lib/config";
import { applyFrame, emptyState, estimateSpeedup, simTime, type LiveFrame, type LiveState } from "@/lib/live";

export type LiveStatus = "connecting" | "live" | "offline";

type Listener = () => void;
type AlertListener = (alerts: Alert[]) => void;

const MAX_BACKOFF_MS = 15_000;
/** No frame for this long while "live" means the stream (not the socket) has stopped. */
export const STALE_AFTER_MS = 45_000;

export class LiveStore {
  state: LiveState = emptyState();
  status: LiveStatus = "connecting";
  version = 0;
  lastFrameMs = 0;
  /** Observed simulated seconds per real second (null until ~15 s of frames). */
  observedSpeedup: number | null = null;
  private clock: { real: number; sim: number }[] = [];
  private ws: WebSocket | null = null;
  private listeners = new Set<Listener>();
  private alertListeners = new Set<AlertListener>();
  private backoff = 1_000;
  private retry: ReturnType<typeof setTimeout> | null = null;
  private stopped = false;

  start(): void {
    this.stopped = false;
    this.connect();
  }

  stop(): void {
    this.stopped = true;
    if (this.retry) clearTimeout(this.retry);
    this.ws?.close();
    this.ws = null;
  }

  subscribe = (fn: Listener): (() => void) => {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  };

  onAlerts(fn: AlertListener): () => void {
    this.alertListeners.add(fn);
    return () => this.alertListeners.delete(fn);
  }

  getVersion = (): number => this.version;

  private emit(): void {
    this.version += 1;
    for (const l of this.listeners) l();
  }

  private connect(): void {
    if (this.stopped) return;
    this.setStatus("connecting");
    let ws: WebSocket;
    try {
      ws = new WebSocket(wsUrl());
    } catch {
      this.scheduleReconnect();
      return;
    }
    this.ws = ws;
    ws.onmessage = (ev: MessageEvent<string>) => {
      let frame: LiveFrame;
      try {
        frame = JSON.parse(ev.data) as LiveFrame;
      } catch {
        return;
      }
      const now = performance.now();
      const fresh = applyFrame(this.state, frame, now);
      this.lastFrameMs = Date.now();
      const sim = simTime(this.state);
      if (sim) {
        this.clock.push({ real: this.lastFrameMs, sim: new Date(sim).getTime() });
        this.clock = this.clock.filter((c) => this.lastFrameMs - c.real <= 90_000);
        this.observedSpeedup = estimateSpeedup(this.clock);
      }
      this.backoff = 1_000;
      this.status = "live";
      this.emit();
      if (fresh.length) for (const l of this.alertListeners) l(fresh);
    };
    ws.onclose = () => {
      if (this.ws === ws) this.ws = null;
      this.scheduleReconnect();
    };
    ws.onerror = () => ws.close();
  }

  private scheduleReconnect(): void {
    if (this.stopped) return;
    this.setStatus("offline");
    if (this.retry) clearTimeout(this.retry);
    this.retry = setTimeout(() => this.connect(), this.backoff);
    this.backoff = Math.min(MAX_BACKOFF_MS, this.backoff * 2);
  }

  private setStatus(s: LiveStatus): void {
    if (this.status !== s) {
      this.status = s;
      this.emit();
    }
  }
}
