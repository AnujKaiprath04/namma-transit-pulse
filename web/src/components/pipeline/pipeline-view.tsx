"use client";

/** Pipeline: is the data platform healthy? Component status, stream micro-batches, freshness, job runs. */

import clsx from "clsx";
import { ArrowRight, BrainCircuit, CheckCircle2, CircleAlert, CircleDashed, ShieldCheck } from "lucide-react";
import { useMemo } from "react";

import { baseOption, Chart, type ChartOption } from "@/components/chart";
import { useLiveStore, useLiveVersion, useTheme } from "@/components/providers";
import { Badge, Card, EmptyState, ErrorState, PageHeader, Skeleton, Stat } from "@/components/ui";
import { useEtaModel, useHealth, usePipelineStatus, type EtaModelInfo, type Health, type PipelineStatus } from "@/lib/api";
import { COLORS, formatAge, formatIST, formatISTDay, formatNumber, rgbCss } from "@/lib/format";

type JobRun = PipelineStatus["latest_runs"][number];
type Batch = PipelineStatus["stream_batches"][number];

function ageSince(ts: string | null | undefined): number | null {
  return ts ? (Date.now() - new Date(ts).getTime()) / 1000 : null;
}

function statusTone(status: string): "good" | "warn" | "bad" | "default" {
  const s = status.toLowerCase();
  if (["success", "ok", "passed", "succeeded"].includes(s)) return "good";
  if (["running", "degraded", "warning"].includes(s)) return "warn";
  if (["failed", "error", "down"].includes(s)) return "bad";
  return "default";
}

export default function PipelineView() {
  const status = usePipelineStatus();
  const health = useHealth();
  const d = status.data;
  const batches = useMemo(() => d?.stream_batches ?? [], [d]);
  const last = batches[batches.length - 1];

  return (
    <div className="mx-auto max-w-7xl p-4 md:p-6">
      <PageHeader
        title="Pipeline"
        description="The plumbing behind the map. Every stream micro-batch and batch job writes a row to serving.pipeline_runs; this page reads it back."
      />

      <Flow health={health.data} loading={health.isLoading} />

      {status.isError ? (
        <ErrorState error={status.error} onRetry={() => status.refetch()} />
      ) : (
        <>
          <div className="mb-4 grid grid-cols-2 gap-3 lg:grid-cols-5">
            <Stat label="Last micro-batch" value={formatAge(ageSince(last?.finished_at))} hint={last?.batch_id != null ? `batch #${last.batch_id}` : undefined} loading={status.isLoading} />
            <Stat label="Input rows" value={formatNumber(last?.input_rows)} hint="GPS pings in that batch" loading={status.isLoading} />
            <Stat label="Throughput" value={last?.rows_per_s != null ? `${formatNumber(last.rows_per_s)}/s` : "–"} loading={status.isLoading} />
            <Stat
              label="Rejected rows"
              value={formatNumber(last?.rejected_rows)}
              hint="Failed validation"
              tone={last?.rejected_rows ? "warn" : "default"}
              loading={status.isLoading}
            />
            <Stat label="Active buses" value={formatNumber(last?.active_vehicles)} loading={status.isLoading} />
          </div>

          <Card className="mb-4" title="Stream micro-batches" subtitle={`Last ${batches.length} batches: processing time (bars) and rows per second (line)`}>
            {status.isLoading ? (
              <Skeleton className="h-60 w-full" />
            ) : batches.length ? (
              <BatchChart batches={batches} />
            ) : (
              <EmptyState title="No micro-batches recorded">
                Start the streaming job with <code className="font-mono">make stream</code> and the simulator with{" "}
                <code className="font-mono">make simulate</code>.
              </EmptyState>
            )}
          </Card>

          <div className="grid gap-4 lg:grid-cols-2">
            <Card title="Freshness" subtitle="When each serving table last changed" bodyClassName="p-0">
              {status.isLoading ? (
                <Skeleton className="m-4 h-28" />
              ) : (
                <Table
                  head={["Table", "Rows", "Updated"]}
                  rows={(d?.freshness ?? []).map((f) => [
                    <span key="t" className="font-mono text-xs">{f.table}</span>,
                    formatNumber(f.rows),
                    <span key="a" className={clsx(f.age_s != null && f.age_s > 120 && f.table.includes("live") && "text-amber")}>
                      {formatAge(f.age_s)}
                    </span>,
                  ])}
                />
              )}
            </Card>
            <Card title="Batch jobs" subtitle="Latest run of each job" bodyClassName="p-0">
              {status.isLoading ? <Skeleton className="m-4 h-28" /> : <Runs runs={d?.latest_runs ?? []} />}
            </Card>
          </div>

          <div className="mt-4 grid gap-4 lg:grid-cols-2">
            <Card title="Scheduled DAGs" subtitle="Airflow runs, newest on the right" bodyClassName="p-0">
              {status.isLoading ? <Skeleton className="m-4 h-28" /> : <DagRuns runs={d?.dag_runs ?? []} />}
            </Card>
            <Card
              title="Data quality"
              subtitle="Great Expectations suites on silver and gold, latest result each"
              bodyClassName="p-0"
              action={d?.quality_checks.length ? <QualityBadge runs={d.quality_checks} /> : undefined}
            >
              {status.isLoading ? (
                <Skeleton className="m-4 h-28" />
              ) : d?.quality_checks.length ? (
                <QualitySuites runs={d.quality_checks} />
              ) : (
                <EmptyState title="No quality checks recorded yet" icon={<ShieldCheck size={28} strokeWidth={1.5} />}>
                  Run <code className="font-mono">make quality</code>, or let the Airflow DAGs run them before each
                  export. The stream already validates every GPS ping and counts rejects above.
                </EmptyState>
              )}
            </Card>
          </div>
          <EtaModelCard />
        </>
      )}
    </div>
  );
}

const ETA_METHODS = [
  { key: "xgboost", label: "XGBoost model" },
  { key: "historical", label: "Historical average" },
  { key: "timetable", label: "Timetable" },
] as const;

/** The published ETA model against its two baselines, on data it never trained on. */
function EtaModelCard() {
  const { data: model, isLoading } = useEtaModel();
  return (
    <Card
      className="mt-4"
      title="ETA model"
      subtitle="Mean absolute error on the held-out last 20% of segments (lower is better)"
      bodyClassName="p-0"
      action={model ? <Badge>{model.version}</Badge> : undefined}
    >
      {isLoading ? (
        <Skeleton className="m-4 h-28" />
      ) : model ? (
        <EtaModelTable model={model} />
      ) : (
        <EmptyState title="No ETA model published yet" icon={<BrainCircuit size={28} strokeWidth={1.5} />}>
          Run <code className="font-mono">make eta</code> once the stream has collected a few hours of GPS. Until then
          the bus drawer shows timetable ETAs.
        </EmptyState>
      )}
    </Card>
  );
}

function EtaModelTable({ model }: { model: EtaModelInfo }) {
  const horizons = [1, 5, 10];
  const best = Math.min(...ETA_METHODS.map((m) => model.horizon[m.key]?.["mae_5_stops_s"] ?? Infinity));
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left text-[11px] text-muted">
            <th className="px-4 py-2 font-normal">Method</th>
            {horizons.map((h) => (
              <th key={h} className="px-4 py-2 text-right font-normal">
                {h} {h === 1 ? "stop" : "stops"} ahead
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {ETA_METHODS.map((m) => (
            <tr key={m.key} className={clsx(model.horizon[m.key]?.["mae_5_stops_s"] === best && "text-accent")}>
              <td className="px-4 py-2">{m.label}</td>
              {horizons.map((h) => {
                const v = model.horizon[m.key]?.[`mae_${h}_stops_s`];
                return (
                  <td key={h} className="tabular px-4 py-2 text-right font-mono">
                    {v === undefined ? "–" : `${Math.round(v)} s`}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="px-4 py-2 text-[11px] text-subtle">
        Trained {formatISTDay(model.trained_at)} on {formatNumber(model.rows["train"] ?? 0)} segments; tested on{" "}
        {formatNumber(model.rows["test"] ?? 0)} later ones. GPS is simulated, so this measures how well the model
        learns the simulator&apos;s traffic, not BMTC&apos;s.
      </p>
    </div>
  );
}

function Flow({ health, loading }: { health: Health | undefined; loading: boolean }) {
  const store = useLiveStore();
  useLiveVersion();
  const ws = store.status;
  const streamAge = ageSince(health?.last_stream_batch_at);
  const exportAge = ageSince(health?.last_export_at);
  const steps: { name: string; detail: string; ok: boolean | null }[] = [
    { name: "Simulator", detail: "GTFS-RT style pings", ok: streamAge == null ? null : streamAge < 120 },
    { name: "Kafka", detail: health?.kafka.detail ?? "bmtc.vehicle_positions", ok: health ? health.kafka.ok : null },
    { name: "Spark streaming", detail: streamAge == null ? "no batches" : `batch ${formatAge(streamAge)}`, ok: streamAge == null ? null : streamAge < 120 },
    { name: "Delta lake", detail: "bronze, silver, gold", ok: streamAge == null ? null : streamAge < 120 },
    { name: "Postgres", detail: exportAge == null ? "serving schema" : `export ${formatAge(exportAge)}`, ok: health ? health.postgres.ok : null },
    { name: "FastAPI", detail: health?.status ?? "unreachable", ok: health ? health.status !== "down" : false },
    { name: "This dashboard", detail: `WebSocket ${ws}`, ok: ws === "live" ? true : ws === "connecting" ? null : false },
  ];
  return (
    <div className="mb-4 overflow-x-auto rounded-xl border border-border bg-card p-3">
      <ol className="flex min-w-max items-center gap-1.5" aria-label="Data flow and component status">
        {steps.map((s, i) => (
          <li key={s.name} className="flex items-center gap-1.5">
            <div className="flex items-center gap-2 rounded-lg border border-border bg-card-2 px-3 py-2">
              {loading ? (
                <CircleDashed size={16} className="text-subtle" />
              ) : s.ok === true ? (
                <CheckCircle2 size={16} className="text-accent" aria-label="healthy" />
              ) : s.ok === false ? (
                <CircleAlert size={16} className="text-red" aria-label="down" />
              ) : (
                <CircleDashed size={16} className="text-amber" aria-label="unknown" />
              )}
              <div>
                <div className="text-xs font-medium">{s.name}</div>
                <div className="max-w-40 truncate text-[11px] text-muted">{s.detail}</div>
              </div>
            </div>
            {i < steps.length - 1 && <ArrowRight size={14} className="text-subtle" aria-hidden />}
          </li>
        ))}
      </ol>
    </div>
  );
}

function BatchChart({ batches }: { batches: Batch[] }) {
  const { theme } = useTheme();
  const option = useMemo<ChartOption>(() => {
    const base = baseOption(theme);
    return {
      ...base,
      grid: { left: 36, right: 44, top: 32, bottom: 28 },
      legend: { ...(base.legend as object), show: true, top: 0, right: 0 },
      tooltip: { ...(base.tooltip as object), trigger: "axis" },
      xAxis: { ...(base.xAxis as object), type: "category", data: batches.map((b) => formatIST(b.finished_at)) },
      yAxis: [
        { ...(base.yAxis as object), type: "value" },
        { ...(base.yAxis as object), type: "value", splitLine: { show: false } },
      ],
      series: [
        {
          name: "Processing time (s)",
          type: "bar",
          barMaxWidth: 10,
          itemStyle: { color: rgbCss(COLORS.green, 0.7), borderRadius: [2, 2, 0, 0] },
          data: batches.map((b) => b.duration_s),
          tooltip: { valueFormatter: (v: number | null) => (v == null ? "–" : `${v.toFixed(1)} s`) },
        },
        {
          name: "Rows per second",
          type: "line",
          yAxisIndex: 1,
          showSymbol: false,
          smooth: true,
          itemStyle: { color: rgbCss(COLORS.blue) },
          data: batches.map((b) => b.rows_per_s),
          tooltip: { valueFormatter: (v: number | null) => (v == null ? "–" : formatNumber(v)) },
        },
      ],
    };
  }, [batches, theme]);
  return <Chart label="Stream micro-batch processing time and throughput" option={option} height={240} />;
}

function Runs({ runs }: { runs: JobRun[] }) {
  if (!runs.length) return <EmptyState title="No runs recorded yet">Batch jobs log here when they run.</EmptyState>;
  return (
    <Table
      head={["Job", "Status", "Started", "Took", "Rows"]}
      rows={runs.map((r) => {
        const ms = r.finished_at ? new Date(r.finished_at).getTime() - new Date(r.started_at).getTime() : 0;
        const took = ms > 0 ? ms / 1000 : null;
        return [
          <span key="j" className="font-mono text-xs">{r.job_name}</span>,
          <Badge key="s" tone={statusTone(r.status)}>{r.status}</Badge>,
          <span key="t">
            {formatISTDay(r.started_at)} {formatIST(r.started_at, false)}
          </span>,
          took == null ? "–" : took < 90 ? `${took.toFixed(1)} s` : `${(took / 60).toFixed(1)} min`,
          formatNumber(r.rows_written),
        ];
      })}
    />
  );
}

function Table({ head, rows }: { head: string[]; rows: React.ReactNode[][] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-border text-left text-xs text-muted">
            {head.map((h, i) => (
              <th key={h} scope="col" className={clsx("px-4 py-2 font-medium", i > 0 && "text-right")}>
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {rows.map((r, i) => (
            <tr key={i} className="hover:bg-card-2">
              {r.map((c, j) => (
                <td key={j} className={clsx("tabular whitespace-nowrap px-4 py-2", j > 0 && "text-right font-mono text-xs")}>
                  {c}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Every DAG the project ships, so a DAG that never ran still shows up. */
const DAGS: { id: string; schedule: string; what: string }[] = [
  { id: "gtfs_refresh", schedule: "Mondays 03:00", what: "GTFS download, bronze to gold, wards, metro, quality, export" },
  { id: "performance", schedule: "Daily 02:30", what: "Performance marts, ETA segments, quality, export, ETA model" },
  { id: "weather", schedule: "Hourly :05", what: "Open-Meteo weather into the lake" },
];

function DagRuns({ runs }: { runs: JobRun[] }) {
  const byDag = new Map<string, JobRun[]>();
  for (const r of runs) {
    const id = r.job_name.replace(/^airflow\./, "");
    byDag.set(id, [...(byDag.get(id) ?? []), r]);
  }
  const ids = [...new Set([...DAGS.map((d) => d.id), ...byDag.keys()])];
  return (
    <ul className="divide-y divide-border">
      {ids.map((id) => {
        const meta = DAGS.find((d) => d.id === id);
        const history = byDag.get(id) ?? [];
        const last = history[0];
        const failedTasks = (last?.details as { failed_tasks?: string[] } | undefined)?.failed_tasks ?? [];
        return (
          <li key={id} className="flex items-center gap-3 px-4 py-3">
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2">
                <span className="font-mono text-sm">{id}</span>
                {last ? <Badge tone={statusTone(last.status)}>{last.status}</Badge> : <Badge>never run</Badge>}
              </div>
              <div className="mt-0.5 truncate text-xs text-muted">
                {meta ? `${meta.schedule} IST · ${meta.what}` : "Airflow DAG"}
                {failedTasks.length > 0 && <span className="text-red"> · failed at {failedTasks.join(", ")}</span>}
              </div>
            </div>
            <div className="flex shrink-0 items-center gap-1" aria-label={`Last ${history.length} runs`}>
              {[...history].reverse().map((r) => (
                <span
                  key={r.started_at}
                  title={`${formatISTDay(r.started_at)} ${formatIST(r.started_at, false)}: ${r.status}`}
                  className={clsx(
                    "h-4 w-1.5 rounded-sm",
                    statusTone(r.status) === "good" ? "bg-accent" : statusTone(r.status) === "bad" ? "bg-red" : "bg-amber",
                  )}
                />
              ))}
            </div>
            <div className="w-24 shrink-0 text-right text-xs text-muted">
              {last ? formatAge(ageSince(last.finished_at ?? last.started_at)) : "–"}
            </div>
          </li>
        );
      })}
    </ul>
  );
}

type QualityDetails = {
  evaluated?: number;
  passed?: number;
  failed_critical?: number;
  failed_warning?: number;
  checks?: {
    expectation: string;
    column: string | string[] | null;
    description?: string | null;
    severity: string;
    success: boolean;
    observed?: unknown;
    unexpected_count?: number | null;
  }[];
};

function QualityBadge({ runs }: { runs: JobRun[] }) {
  const failed = runs.filter((r) => r.status === "failed").length;
  return failed ? (
    <Badge tone="bad">{failed} failing</Badge>
  ) : (
    <Badge tone="good">{runs.length} suites passing</Badge>
  );
}

function QualitySuites({ runs }: { runs: JobRun[] }) {
  return (
    <ul className="max-h-[360px] divide-y divide-border overflow-y-auto">
      {runs.map((r) => {
        const d = r.details as QualityDetails;
        const failing = (d.checks ?? []).filter((c) => !c.success);
        return (
          <li key={r.job_name} className="px-4 py-2.5">
            <div className="flex items-center gap-3">
              <span className="min-w-0 flex-1 truncate font-mono text-xs">{r.job_name.replace(/^quality\./, "")}</span>
              {d.failed_warning ? <Badge tone="warn">{d.failed_warning} warning</Badge> : null}
              <Badge tone={r.status === "failed" ? "bad" : "good"}>
                {d.passed ?? "?"}/{d.evaluated ?? "?"} passed
              </Badge>
              <span className="tabular w-28 shrink-0 text-right font-mono text-xs text-muted">
                {formatNumber(r.rows_written)} rows
              </span>
            </div>
            {failing.length > 0 && (
              <ul className="mt-1.5 space-y-0.5">
                {failing.map((c, i) => (
                  <li key={i} className={clsx("text-xs", c.severity === "critical" ? "text-red" : "text-amber")}>
                    {c.description ??
                      `${c.expectation.replace(/^expect_/, "").replaceAll("_", " ")}${c.column ? ` (${[c.column].flat().join(", ")})` : ""}`}
                    {c.unexpected_count != null && ` · ${formatNumber(c.unexpected_count)} rows`}
                  </li>
                ))}
              </ul>
            )}
          </li>
        );
      })}
    </ul>
  );
}
