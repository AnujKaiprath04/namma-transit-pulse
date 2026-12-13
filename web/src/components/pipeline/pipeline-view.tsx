"use client";

/** Pipeline: is the data platform healthy? Component status, stream micro-batches, freshness, job runs. */

import clsx from "clsx";
import { ArrowRight, CheckCircle2, CircleAlert, CircleDashed, ShieldCheck } from "lucide-react";
import { useMemo } from "react";

import { baseOption, Chart, type ChartOption } from "@/components/chart";
import { useLiveStore, useLiveVersion, useTheme } from "@/components/providers";
import { Badge, Card, EmptyState, ErrorState, PageHeader, Skeleton, Stat } from "@/components/ui";
import { useHealth, usePipelineStatus, type Health, type PipelineStatus } from "@/lib/api";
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
            <Card title="Job runs" subtitle="Latest run of each job" bodyClassName="p-0">
              {status.isLoading ? <Skeleton className="m-4 h-28" /> : <Runs runs={d?.latest_runs ?? []} />}
            </Card>
          </div>

          <Card className="mt-4" title="Data quality" subtitle="Expectation suites run against bronze, silver and gold" bodyClassName="p-0">
            {status.isLoading ? (
              <Skeleton className="m-4 h-20" />
            ) : d?.quality_checks.length ? (
              <Runs runs={d.quality_checks} />
            ) : (
              <EmptyState title="No quality checks recorded yet" icon={<ShieldCheck size={28} strokeWidth={1.5} />}>
                Great Expectations suites run from the Airflow DAGs and report here. The stream already
                validates every GPS ping (coordinates, speed, timestamps) and counts rejects above.
              </EmptyState>
            )}
          </Card>
        </>
      )}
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
    { name: "Kafka", detail: health?.kafka.detail ?? "bmtc.gps_raw", ok: health ? health.kafka.ok : null },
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
