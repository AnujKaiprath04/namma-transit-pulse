"use client";

/** What-if controls: rain, simulation speed, pause, reset (breakdowns live in the bus drawer). */

import clsx from "clsx";
import { ChevronDown, CloudRain, FlaskConical, Pause, Play, RotateCcw } from "lucide-react";
import { useState } from "react";

import { Button, Segmented } from "@/components/ui";
import { useWhatIf } from "@/lib/api";
import type { LiveConditions } from "@/lib/live";

const SPEEDS = [1, 5, 10, 20, 60];

export function WhatIfPanel({
  conditions,
  enabled,
  observedSpeedup,
}: {
  conditions: LiveConditions | null;
  enabled: boolean;
  observedSpeedup: number | null;
}) {
  const [open, setOpen] = useState(false);
  const [rain, setRain] = useState<number | null>(null);
  const w = useWhatIf();
  const busy = w.rain.isPending || w.speedup.isPending || w.paused.isPending || w.reset.isPending;
  const error = w.rain.error ?? w.speedup.error ?? w.paused.error ?? w.reset.error;
  const rainShown = rain ?? conditions?.rain_mm_per_h ?? 0;
  const speed = observedSpeedup ?? conditions?.speedup ?? 1;
  const nearest = SPEEDS.reduce((best, s) => (Math.abs(s - speed) < Math.abs(best - speed) ? s : best), SPEEDS[0]);

  return (
    <div className="w-[min(300px,calc(100vw-24px))] rounded-xl border border-border bg-card shadow-lg shadow-black/20">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex w-full items-center gap-2 px-3 py-2.5 text-sm font-medium"
      >
        <FlaskConical size={15} className="text-accent" />
        What if…
        <span className="ml-auto flex items-center gap-1.5 text-xs font-normal text-muted">
          {conditions && conditions.rain_mm_per_h > 0 && (
            <span className="flex items-center gap-0.5 text-blue">
              <CloudRain size={12} />
              {conditions.rain_mm_per_h}
            </span>
          )}
          <ChevronDown size={15} className={clsx("transition-transform", open && "rotate-180")} />
        </span>
      </button>
      {open && (
        <div className="space-y-4 border-t border-border px-3 py-3">
          {!enabled ? (
            <p className="text-xs text-muted">What-if controls are switched off on this deployment.</p>
          ) : (
            <>
              <div>
                <label htmlFor="rain" className="mb-1 flex items-center justify-between text-xs text-muted">
                  <span className="flex items-center gap-1">
                    <CloudRain size={13} /> Rain
                  </span>
                  <span className="tabular font-mono text-fg">{rainShown} mm/h</span>
                </label>
                <input
                  id="rain"
                  type="range"
                  min={0}
                  max={30}
                  step={2}
                  value={rainShown}
                  disabled={busy}
                  onChange={(e) => setRain(Number(e.target.value))}
                  onPointerUp={() => rain !== null && w.rain.mutate(rain, { onSettled: () => setRain(null) })}
                  onKeyUp={() => rain !== null && w.rain.mutate(rain, { onSettled: () => setRain(null) })}
                  className="w-full accent-[var(--accent)]"
                />
                <p className="mt-1 text-[11px] text-subtle">Each mm/h adds about 3% to travel times, up to +60% at 20 mm/h.</p>
              </div>
              <div>
                <div className="mb-1 text-xs text-muted">Simulation speed</div>
                <Segmented
                  label="Simulation speed"
                  value={nearest}
                  options={SPEEDS.map((s) => ({ value: s, label: `${s}×` }))}
                  onChange={(s) => w.speedup.mutate(s)}
                />
              </div>
              <div className="flex gap-2">
                <Button size="sm" disabled={busy} onClick={() => w.paused.mutate(!conditions?.paused)}>
                  {conditions?.paused ? <Play size={13} /> : <Pause size={13} />}
                  {conditions?.paused ? "Resume" : "Pause"}
                </Button>
                <Button size="sm" variant="ghost" disabled={busy} onClick={() => w.reset.mutate()}>
                  <RotateCcw size={13} /> Reset
                </Button>
              </div>
              <p className="text-[11px] text-subtle">Click a bus to simulate a breakdown.</p>
              {error && <p className="text-xs text-red">{error.message}</p>}
            </>
          )}
        </div>
      )}
    </div>
  );
}
