"""Command line entry point: ``python -m simulator.main``.

Why a real-time loop: the dashboard should feel live, so one tick (10 simulated seconds) is
emitted every ``10 / speedup`` wall-clock seconds. ``--speedup 10`` makes a demo GIF move;
the what-if panel can change it while running through the control topic.

Examples:
    python -m simulator.main --dry-run --max-vehicles 20 --ticks 3
    python -m simulator.main --routes 500-D,335-E,KBS-1K --speedup 10
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import time
from datetime import datetime
from pathlib import Path
from types import FrameType

from simulator.control import Conditions
from simulator.engine import IST, Simulation
from simulator.gtfs_loader import load_network
from simulator.producer import KafkaControlSource, KafkaSink, Sink, StdoutSink

log = logging.getLogger("simulator")


def resolve_gtfs_dir(path: str | None) -> Path:
    """Use --gtfs-dir, else the folder recorded by the download job's latest.json."""
    if path:
        return Path(path)
    manifest = Path(os.getenv("GTFS_MANIFEST", "data/gtfs/latest.json"))
    if not manifest.exists():
        raise SystemExit(f"{manifest} not found: run `make seed` (or pass --gtfs-dir) first")
    extracted = Path(json.loads(manifest.read_text())["extracted_path"])
    # latest.json may hold the path as seen by another container; fall back to a sibling.
    return extracted if extracted.exists() else manifest.parent / "extracted" / extracted.name


def parse_start(value: str | None) -> float:
    """``HH:MM`` today in IST, a full ISO timestamp, or now."""
    if not value:
        return time.time()
    if len(value) <= 5 and ":" in value:
        h, m = (int(x) for x in value.split(":"))
        now = datetime.now(IST)
        return now.replace(hour=h, minute=m, second=0, microsecond=0).timestamp()
    dt = datetime.fromisoformat(value)
    return (dt if dt.tzinfo else dt.replace(tzinfo=IST)).timestamp()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="BMTC GPS simulator")
    p.add_argument("--gtfs-dir", help="Extracted GTFS folder (default: from latest.json)")
    p.add_argument(
        "--routes",
        default=os.getenv("SIM_ROUTES") or None,
        help="Comma-separated route short names or ids to simulate",
    )
    p.add_argument("--max-vehicles", type=int, default=int(os.getenv("SIM_MAX_VEHICLES", "300")))
    p.add_argument("--speedup", type=float, default=float(os.getenv("SIM_SPEEDUP", "1")))
    p.add_argument("--start", default=os.getenv("SIM_START"), help="HH:MM (IST) or ISO time")
    p.add_argument("--rain", type=float, default=0.0, help="Rain in mm/h at start")
    p.add_argument("--seed", type=int, default=int(os.getenv("SIM_SEED", "42")))
    p.add_argument("--tick", type=float, default=10.0, help="Simulated seconds per tick")
    p.add_argument("--ticks", type=int, default=0, help="Stop after N ticks (0 = forever)")
    p.add_argument("--dry-run", action="store_true", help="Print JSON instead of producing")
    p.add_argument("--no-pacing", action="store_true", help="Tick as fast as possible")
    return p


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    args = build_parser().parse_args(argv)
    routes = [r.strip() for r in args.routes.split(",")] if args.routes else None

    network = load_network(resolve_gtfs_dir(args.gtfs_dir), set(routes) if routes else None)
    sim = Simulation(
        network,
        start_epoch_s=parse_start(args.start),
        max_vehicles=args.max_vehicles,
        tick_s=args.tick,
        seed=args.seed,
        route_order=routes,
    )
    conditions = Conditions(rain_mm_per_h=args.rain, speedup=args.speedup)

    bootstrap = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:29092")
    sink: Sink
    control: KafkaControlSource | None = None
    if args.dry_run:
        sink = StdoutSink()
    else:
        sink = KafkaSink(bootstrap, os.getenv("KAFKA_TOPIC_POSITIONS", "bmtc.vehicle_positions"))
        control = KafkaControlSource(
            bootstrap,
            os.getenv("KAFKA_TOPIC_SIM_CONTROL", "bmtc.sim_control"),
            group_id=f"simulator-{os.getpid()}-{int(time.time())}",
        )

    stopping = False

    def _stop(_sig: int, _frame: FrameType | None) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    log.info(
        "Starting at %s IST, speedup %.1fx",
        sim.local_now.strftime("%Y-%m-%d %H:%M"),
        conditions.speedup,
    )
    n = 0
    try:
        while not stopping and (args.ticks == 0 or n < args.ticks):
            started = time.monotonic()
            if control:
                control.poll(conditions.apply_raw)
            if conditions.paused:
                time.sleep(0.5)
                continue
            for msg in sim.tick(conditions):
                sink.send(str(msg["vehicle_id"]), msg)
            n += 1
            if n % 30 == 0 or n == 1:
                s = sim.stats()
                log.info(
                    "sim %s | buses %d | broken %d | avg delay %.0fs | rain %.1f | x%.1f",
                    sim.local_now.strftime("%H:%M:%S"), s.active, s.broken_down,
                    s.avg_delay_s, conditions.rain_mm_per_h, conditions.speedup,
                )  # fmt: skip
            if not args.no_pacing:
                wait = args.tick / conditions.speedup - (time.monotonic() - started)
                if wait > 0:
                    time.sleep(wait)
    finally:
        sink.flush()
        if control:
            control.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
