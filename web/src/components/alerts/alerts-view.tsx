"use client";

/**
 * Alerts: every bunching, stall and congestion alert, newest first. History comes from the
 * API; new alerts stream in over the shared WebSocket. Clicking one flies the Live Map to it.
 */

import clsx from "clsx";
import { ChevronRight, Search } from "lucide-react";
import { useRouter } from "next/navigation";
import { useDeferredValue, useMemo, useState } from "react";

import { baseOption, Chart, type ChartOption } from "@/components/chart";
import { ALERT_META, describeAlert } from "@/components/live/alert-meta";
import { useFocus, useLiveStore, useLiveVersion, useTheme } from "@/components/providers";
import { Badge, Card, EmptyState, ErrorState, PageHeader, Segmented, Skeleton } from "@/components/ui";
import { useAlerts, type Alert, type AlertType } from "@/lib/api";
import { formatIST, formatISTDay, rgbCss } from "@/lib/format";
import { sortedAlerts } from "@/lib/live";

const TYPES = Object.keys(ALERT_META) as AlertType[];
const BUCKET_MS = 15 * 60_000;
const WINDOW_MS = 4 * 3600_000;
const PAGE = 100;

type Severity = "all" | "critical";

export default function AlertsView() {
  const history = useAlerts({ limit: 1000 });
  const store = useLiveStore();
  const version = useLiveVersion();
  const router = useRouter();
  const { requestFocus } = useFocus();

  const [types, setTypes] = useState<Set<AlertType>>(() => new Set(TYPES));
  const [severity, setSeverity] = useState<Severity>("all");
  const [text, setText] = useState("");
  const [shown, setShown] = useState(PAGE);
  const query = useDeferredValue(text.trim().toLowerCase());

  // History plus whatever the WebSocket has brought since; the store wins on duplicates.
  const all = useMemo(() => {
    const merged = new Map<string, Alert>();
    for (const a of history.data ?? []) merged.set(a.alert_id, a);
    for (const a of sortedAlerts(store.state)) merged.set(a.alert_id, a);
    return [...merged.values()].sort((a, b) => b.event_ts.localeCompare(a.event_ts));
    // `version` changes whenever the live store applies a frame.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [history.data, store, version]);

  const matchesText = (a: Alert) =>
    !query ||
    (a.route_short_name ?? "").toLowerCase().includes(query) ||
    (a.vehicle_ids ?? []).some((v) => v.toLowerCase().includes(query)) ||
    describeAlert(a).toLowerCase().includes(query);

  const base = useMemo(
    () => all.filter((a) => (severity === "all" || a.severity === "critical") && matchesText(a)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [all, severity, query],
  );
  const counts = useMemo(() => {
    const c = Object.fromEntries(TYPES.map((t) => [t, 0])) as Record<AlertType, number>;
    for (const a of base) c[a.alert_type] += 1;
    return c;
  }, [base]);
  const visible = useMemo(() => base.filter((a) => types.has(a.alert_type)), [base, types]);

  const toggle = (t: AlertType) =>
    setTypes((cur) => {
      const next = new Set(cur);
      if (next.has(t) && next.size > 1) next.delete(t);
      else next.add(t);
      return next;
    });

  const open = (a: Alert) => {
    if (a.lon == null || a.lat == null) return;
    requestFocus({ lon: a.lon, lat: a.lat, zoom: 14.5, alertId: a.alert_id, routeId: a.alert_type === "congestion" ? null : a.route_id });
    router.push("/");
  };

  return (
    <div className="mx-auto max-w-5xl p-4 md:p-6">
      <PageHeader
        title="Alerts"
        description="Raised by the streaming job each micro-batch: buses bunching on a route, buses stalled in traffic, and areas where the average speed collapses."
      />

      <div className="mb-4 flex flex-wrap items-center gap-2">
        {TYPES.map((t) => {
          const meta = ALERT_META[t];
          const on = types.has(t);
          return (
            <button
              key={t}
              type="button"
              aria-pressed={on}
              onClick={() => toggle(t)}
              className={clsx(
                "inline-flex items-center gap-2 rounded-lg border px-3 py-1.5 text-sm transition-colors",
                on ? "border-border bg-card text-fg" : "border-transparent bg-transparent text-subtle line-through",
              )}
            >
              <span style={{ color: rgbCss(meta.color) }}>{meta.icon}</span>
              {meta.label}
              <span className="tabular font-mono text-xs text-muted">{counts[t]}</span>
            </button>
          );
        })}
        <Segmented<Severity>
          label="Severity"
          value={severity}
          onChange={setSeverity}
          options={[
            { value: "all", label: "All" },
            { value: "critical", label: "Critical only" },
          ]}
        />
        <label className="relative ml-auto w-full sm:w-64">
          <span className="sr-only">Filter by route or bus</span>
          <Search size={14} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-subtle" />
          <input
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="Route or bus, e.g. 500D"
            className="h-9 w-full rounded-lg border border-border bg-card pl-8 pr-3 text-sm outline-none placeholder:text-subtle focus:border-accent/60"
          />
        </label>
      </div>

      <Card className="mb-4" title="Alerts over time" subtitle="Last 4 simulated hours, per 15 minutes, by type">
        {history.isLoading ? <Skeleton className="h-40 w-full" /> : <TimelineChart alerts={visible} />}
      </Card>

      <Card bodyClassName="p-0" title="Feed" action={<Badge>{visible.length} shown</Badge>}>
        {history.isError && !all.length ? (
          <ErrorState error={history.error} onRetry={() => history.refetch()} />
        ) : history.isLoading ? (
          <div className="space-y-2 p-4">
            {Array.from({ length: 8 }, (_, i) => (
              <Skeleton key={i} className="h-12 w-full" />
            ))}
          </div>
        ) : !visible.length ? (
          <EmptyState title={all.length ? "No alerts match these filters" : "No alerts yet"}>
            {all.length ? "Try another type or clear the search." : "Alerts appear once the simulator and the streaming job are running."}
          </EmptyState>
        ) : (
          <>
            <ul className="divide-y divide-border">
              {visible.slice(0, shown).map((a) => (
                <AlertRow key={a.alert_id} alert={a} onOpen={open} />
              ))}
            </ul>
            {visible.length > shown && (
              <button
                type="button"
                onClick={() => setShown((n) => n + PAGE)}
                className="w-full border-t border-border py-3 text-sm text-muted hover:bg-card-2 hover:text-fg"
              >
                Show {Math.min(PAGE, visible.length - shown)} more
              </button>
            )}
          </>
        )}
      </Card>
    </div>
  );
}

function AlertRow({ alert: a, onOpen }: { alert: Alert; onOpen: (a: Alert) => void }) {
  const meta = ALERT_META[a.alert_type];
  const locatable = a.lon != null && a.lat != null;
  return (
    <li>
      <button
        type="button"
        disabled={!locatable}
        onClick={() => onOpen(a)}
        className="group flex w-full items-center gap-3 px-4 py-3 text-left transition-colors hover:bg-card-2 disabled:cursor-default"
      >
        <span
          className="grid size-8 shrink-0 place-items-center rounded-lg"
          style={{ background: rgbCss(meta.color, 0.12), color: rgbCss(meta.color) }}
        >
          {meta.icon}
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex items-center gap-2">
            <span className="truncate text-sm">{describeAlert(a)}</span>
            {a.severity === "critical" && <Badge tone="bad">critical</Badge>}
          </span>
          <span className="mt-0.5 block truncate text-xs text-muted">
            {meta.label}
            {a.vehicle_ids?.length ? ` · ${a.vehicle_ids.join(", ")}` : ""}
          </span>
        </span>
        <span className="shrink-0 text-right">
          <span className="tabular block font-mono text-sm">{formatIST(a.event_ts, false)}</span>
          <span className="block text-[11px] text-subtle">{formatISTDay(a.event_ts)}</span>
        </span>
        {locatable && <ChevronRight size={16} className="shrink-0 text-subtle transition-transform group-hover:translate-x-0.5" />}
      </button>
    </li>
  );
}

function TimelineChart({ alerts }: { alerts: Alert[] }) {
  const { theme } = useTheme();
  const option = useMemo<ChartOption>(() => {
    const base = baseOption(theme);
    // Only the last few simulated hours: older alerts may come from an earlier simulated day.
    const newest = alerts.reduce((m, a) => Math.max(m, new Date(a.event_ts).getTime()), 0);
    const buckets = new Map<number, Record<AlertType, number>>();
    for (const a of alerts) {
      if (new Date(a.event_ts).getTime() < newest - WINDOW_MS) continue;
      const k = Math.floor(new Date(a.event_ts).getTime() / BUCKET_MS) * BUCKET_MS;
      const b = buckets.get(k) ?? { bunching: 0, stall: 0, congestion: 0 };
      b[a.alert_type] += 1;
      buckets.set(k, b);
    }
    // Every bucket in the window, so quiet quarter-hours show as gaps instead of vanishing.
    const known = [...buckets.keys()];
    const keys: number[] = [];
    if (known.length) for (let k = Math.min(...known); k <= Math.max(...known); k += BUCKET_MS) keys.push(k);
    return {
      ...base,
      grid: { left: 36, right: 12, top: 28, bottom: 24 },
      legend: { ...(base.legend as object), show: true, top: 0, right: 0 },
      tooltip: { ...(base.tooltip as object), trigger: "axis", axisPointer: { type: "shadow" } },
      xAxis: { ...(base.xAxis as object), type: "category", data: keys.map((k) => formatIST(k, false)) },
      yAxis: { ...(base.yAxis as object), type: "value", minInterval: 1 },
      series: TYPES.map((t) => ({
        name: ALERT_META[t].label,
        type: "bar",
        stack: "alerts",
        barMaxWidth: 22,
        itemStyle: { color: rgbCss(ALERT_META[t].color, 0.85) },
        data: keys.map((k) => buckets.get(k)?.[t] ?? 0),
      })),
    };
  }, [alerts, theme]);
  if (!alerts.length) return <EmptyState title="Nothing to chart yet" />;
  return <Chart label="Stacked bar chart of alerts per 15 minutes" option={option} height={180} />;
}
