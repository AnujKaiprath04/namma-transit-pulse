"use client";

/** Toasts for alerts as they happen; clicking one flies the Live Map to it. */

import clsx from "clsx";
import { X } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { ALERT_META, describeAlert } from "@/components/live/alert-meta";
import { useFocus, useLiveStore } from "@/components/providers";
import type { Alert } from "@/lib/api";
import { formatIST, rgbCss } from "@/lib/format";

const MAX_TOASTS = 3;
const TTL_MS = 7_000;
/** Don't bury the screen when a batch brings many alerts at once. */
const MAX_PER_BATCH = 2;

export function AlertToasts() {
  const store = useLiveStore();
  const router = useRouter();
  const { requestFocus } = useFocus();
  const [toasts, setToasts] = useState<Alert[]>([]);
  const timers = useRef(new Map<string, ReturnType<typeof setTimeout>>());

  useEffect(() => {
    const t = timers.current;
    const off = store.onAlerts((fresh) => {
      const picked = [...fresh]
        .sort((a, b) => (a.severity === "critical" ? -1 : 0) - (b.severity === "critical" ? -1 : 0))
        .slice(0, MAX_PER_BATCH);
      setToasts((cur) => [...picked, ...cur].slice(0, MAX_TOASTS));
      for (const a of picked) {
        t.set(
          a.alert_id,
          setTimeout(() => setToasts((cur) => cur.filter((x) => x.alert_id !== a.alert_id)), TTL_MS),
        );
      }
    });
    return () => {
      off();
      for (const id of t.values()) clearTimeout(id);
    };
  }, [store]);

  const dismiss = (id: string) => setToasts((cur) => cur.filter((x) => x.alert_id !== id));

  if (!toasts.length) return null;
  return (
    <div
      aria-live="polite"
      className="pointer-events-none fixed bottom-16 right-3 z-50 flex w-[min(340px,calc(100vw-24px))] flex-col gap-2 md:bottom-4"
    >
      {toasts.map((a) => {
        const meta = ALERT_META[a.alert_type];
        return (
          <div
            key={a.alert_id}
            className="toast-in pointer-events-auto flex items-start gap-2.5 rounded-xl border border-border bg-card p-3 shadow-lg shadow-black/30"
          >
            <span
              className="mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-md"
              style={{ background: rgbCss(meta.color, 0.15), color: rgbCss(meta.color) }}
            >
              {meta.icon}
            </span>
            <button
              type="button"
              className="min-w-0 flex-1 text-left"
              onClick={() => {
                if (a.lat !== null && a.lon !== null) {
                  requestFocus({ lon: a.lon, lat: a.lat, zoom: 15, alertId: a.alert_id, routeId: a.route_id });
                  router.push("/");
                }
                dismiss(a.alert_id);
              }}
            >
              <div className="flex items-center gap-2 text-xs">
                <span className={clsx("font-semibold")} style={{ color: rgbCss(meta.color) }}>
                  {meta.label}
                </span>
                {a.severity === "critical" && <span className="text-red">critical</span>}
                <span className="tabular ml-auto font-mono text-subtle">{formatIST(a.event_ts, false)}</span>
              </div>
              <div className="mt-0.5 truncate text-sm">{describeAlert(a)}</div>
            </button>
            <button
              type="button"
              aria-label="Dismiss"
              onClick={() => dismiss(a.alert_id)}
              className="text-subtle hover:text-fg"
            >
              <X size={14} />
            </button>
          </div>
        );
      })}
    </div>
  );
}
