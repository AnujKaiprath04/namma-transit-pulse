import { ArrowDown, ArrowRight, ExternalLink } from "lucide-react";
import type { Metadata } from "next";
import type { ReactNode } from "react";

import { REPO_URL } from "@/lib/config";

export const metadata: Metadata = { title: "About" };

const doc = (path: string) => `${REPO_URL}/blob/main/${path}`;

type Box = { name: string; tech: string; note: string };

const LANES: { title: string; boxes: Box[] }[] = [
  {
    title: "Sources",
    boxes: [
      { name: "BMTC GTFS", tech: "Vonter/bmtc-gtfs", note: "5,005 routes, 10,171 stops, 67k trips (unofficial)" },
      { name: "Namma Metro GTFS", tech: "Vonter/bmrcl-gtfs", note: "4 lines, 88 stations, for first/last-mile bus access (unofficial)" },
      { name: "BBMP wards", tech: "DataMeet", note: "198 ward outlines with Census 2011 population" },
      { name: "GPS simulator", tech: "Python", note: "Drives buses along real shapes on the real timetable, emits GTFS-RT style JSON" },
    ],
  },
  {
    title: "Ingest",
    boxes: [
      { name: "Kafka (KRaft)", tech: "bmtc.vehicle_positions", note: "Keyed by vehicle; compacted bmtc.sim_control topic for what-if" },
      { name: "Batch load", tech: "Spark", note: "GTFS text files into bronze, partitioned by feed version" },
    ],
  },
  {
    title: "Process",
    boxes: [
      { name: "Structured Streaming", tech: "Spark 3.5 + Delta", note: "Validate, dedupe, map-match to stops, schedule deviation, alerts" },
      { name: "Medallion lake", tech: "Delta on MinIO / S3", note: "Bronze, silver, gold; idempotent MERGE and replaceWhere" },
    ],
  },
  {
    title: "Serve",
    boxes: [
      { name: "Postgres", tech: "serving schema", note: "Live tables from the stream, marts exported from gold" },
      { name: "FastAPI", tech: "REST + WebSocket", note: "One broadcaster diffs live vehicles to every browser" },
      { name: "This dashboard", tech: "Next.js + deck.gl", note: "MapLibre basemap, 300+ animated buses at 60 fps" },
    ],
  },
];

const DECISIONS = [
  ["Why simulate GPS", "docs/decisions/0001-simulated-gps.md"],
  ["Why Delta Lake and a medallion layout", "docs/decisions/0002-delta-lake-medallion.md"],
  ["Local S3 with a community MinIO build", "docs/decisions/0003-minio-community-build.md"],
  ["How the simulator models delay", "docs/decisions/0004-simulator-delay-model.md"],
  ["Streaming design and alert rules", "docs/decisions/0005-streaming-design.md"],
  ["Serving layer and API", "docs/decisions/0006-serving-layer-and-api.md"],
] as const;

export default function AboutPage() {
  return (
    <div className="mx-auto max-w-5xl p-4 md:p-6">
      <header className="mb-6">
        <h1 className="text-2xl font-semibold tracking-tight">
          Namma Transit Pulse <span className="text-muted">· ನಮ್ಮ</span>
        </h1>
        <p className="mt-2 max-w-3xl text-sm leading-relaxed text-muted">
          A real-time data platform for Bengaluru&apos;s BMTC buses, built as a data-engineering portfolio project. It
          streams bus positions through Kafka and Spark into a Delta Lake, detects bunching, stalls and congestion as they
          happen, and serves it all to this dashboard.
        </p>
      </header>

      <Section title="Read this first">
        <div className="grid gap-3 md:grid-cols-2">
          <Callout tone="amber" title="The live GPS is simulated">
            BMTC&apos;s bus GPS feed is not public. A simulator drives buses along the real route shapes on the real
            timetable, with traffic, dwell time and noise, and emits messages shaped like GTFS-Realtime VehiclePosition. A
            real feed could replace it without changing anything downstream.
          </Callout>
          <Callout tone="blue" title="The timetable is unofficial">
            Routes, stops and schedules come from a community GTFS feed scraped from the Namma BMTC app. Timings are not
            exact, so treat delays and headways as patterns, not facts about a specific bus.
          </Callout>
        </div>
      </Section>

      <Section title="Architecture">
        <div className="overflow-x-auto rounded-xl border border-border bg-card p-4">
          <div className="grid min-w-[760px] grid-cols-[repeat(4,1fr)] gap-x-8">
            {LANES.map((lane, i) => (
              <div key={lane.title} className="relative flex flex-col gap-3">
                <div className="text-[11px] font-semibold uppercase tracking-wider text-subtle">{lane.title}</div>
                {lane.boxes.map((b, j) => (
                  <div key={b.name} className="relative">
                    <div className="rounded-lg border border-border bg-card-2 p-3">
                      <div className="text-sm font-medium">{b.name}</div>
                      <div className="font-mono text-[11px] text-accent">{b.tech}</div>
                      <div className="mt-1 text-xs leading-snug text-muted">{b.note}</div>
                    </div>
                    {i === LANES.length - 1 && j < lane.boxes.length - 1 && (
                      <ArrowDown size={14} className="mx-auto mt-1 -mb-2 text-subtle" aria-hidden />
                    )}
                  </div>
                ))}
                {i < LANES.length - 1 && (
                  <ArrowRight size={16} className="absolute -right-6 top-1/2 text-accent" aria-hidden />
                )}
              </div>
            ))}
          </div>
          <p className="mt-4 text-xs text-muted">
            Airflow schedules the batch side (GTFS refresh, gold marts, export, quality checks), and Terraform deploys the same
            containers to AWS for a demo and tears them down again.{" "}
            <a className="text-accent hover:underline" href={doc("docs/architecture.md")} target="_blank" rel="noreferrer">
              Full architecture notes
            </a>
          </p>
        </div>
      </Section>

      <Section title="What each page shows">
        <dl className="grid gap-x-6 gap-y-3 text-sm sm:grid-cols-2">
          {[
            ["Live Map", "Every simulated bus, coloured by delay, with alerts pulsing where they happen. Try the what-if panel: rain slows the city, a breakdown stalls a bus."],
            ["Corridors", "Speed on the main arterials by hour and weekday, from GPS pings aggregated into H3 hexagons."],
            ["Route Health", "Headway regularity and bunching for one route, and where along it delay builds up."],
            ["Network", "The shape of the network from the timetable: route lengths, service classes, busiest stops."],
            ["Alerts", "Every bunching, stall and congestion alert, filterable, newest first."],
            ["Pipeline", "Micro-batch timings, table freshness and job runs: the platform watching itself."],
          ].map(([k, v]) => (
            <div key={k} className="rounded-lg border border-border bg-card p-3">
              <dt className="font-medium">{k}</dt>
              <dd className="mt-0.5 text-xs leading-relaxed text-muted">{v}</dd>
            </div>
          ))}
        </dl>
      </Section>

      <Section title="Design decisions">
        <ul className="grid gap-2 sm:grid-cols-2">
          {DECISIONS.map(([label, path]) => (
            <li key={path}>
              <a
                href={doc(path)}
                target="_blank"
                rel="noreferrer"
                className="flex items-center justify-between gap-2 rounded-lg border border-border bg-card px-3 py-2 text-sm transition-colors hover:border-accent/50"
              >
                {label}
                <ExternalLink size={14} className="shrink-0 text-subtle" />
              </a>
            </li>
          ))}
        </ul>
      </Section>

      <Section title="Credits">
        <ul className="space-y-1.5 text-sm text-muted">
          <li>
            Timetable data:{" "}
            <a className="text-accent hover:underline" href="https://github.com/Vonter/bmtc-gtfs" target="_blank" rel="noreferrer">
              Vonter/bmtc-gtfs
            </a>
            , a community GTFS feed for BMTC; metro timetable:{" "}
            <a className="text-accent hover:underline" href="https://github.com/Vonter/bmrcl-gtfs" target="_blank" rel="noreferrer">
              Vonter/bmrcl-gtfs
            </a>{" "}
            (ODbL), built from BMRCL&apos;s published timings.
          </li>
          <li>
            Ward boundaries and Census 2011 population:{" "}
            <a
              className="text-accent hover:underline"
              href="https://github.com/datameet/Municipal_Spatial_Data"
              target="_blank"
              rel="noreferrer"
            >
              DataMeet Municipal_Spatial_Data
            </a>{" "}
            (CC BY-SA 2.5 India).
          </li>
          <li>
            Map data ©{" "}
            <a className="text-accent hover:underline" href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">
              OpenStreetMap contributors
            </a>
            , basemap ©{" "}
            <a className="text-accent hover:underline" href="https://carto.com/attributions" target="_blank" rel="noreferrer">
              CARTO
            </a>
            .
          </li>
          <li>Not affiliated with BMTC, BMRCL or the Government of Karnataka.</li>
          <li>
            Source code:{" "}
            <a className="text-accent hover:underline" href={REPO_URL} target="_blank" rel="noreferrer">
              {REPO_URL.replace("https://", "")}
            </a>
          </li>
        </ul>
      </Section>
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mb-8">
      <h2 className="mb-3 text-sm font-semibold uppercase tracking-wider text-muted">{title}</h2>
      {children}
    </section>
  );
}

function Callout({ tone, title, children }: { tone: "amber" | "blue"; title: string; children: ReactNode }) {
  return (
    <div
      className={
        "rounded-xl border p-4 " + (tone === "amber" ? "border-amber/30 bg-amber/5" : "border-blue/30 bg-blue/5")
      }
    >
      <div className={"text-sm font-semibold " + (tone === "amber" ? "text-amber" : "text-blue")}>{title}</div>
      <p className="mt-1 text-xs leading-relaxed text-muted">{children}</p>
    </div>
  );
}
