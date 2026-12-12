"use client";

/** Layout chrome: left sidebar (bottom bar on phones), top bar, and alert toasts. */

import clsx from "clsx";
import {
  Activity,
  Bell,
  CloudRain,
  Info,
  Map as MapIcon,
  Moon,
  Network,
  Route as RouteIcon,
  Sun,
  Workflow,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";

import { STALE_AFTER_MS } from "@/components/live/live-store";
import { AlertToasts } from "@/components/live/alert-toasts";
import { useLiveStore, useLiveVersion, useTheme } from "@/components/providers";
import { REPO_URL } from "@/lib/config";
import { formatIST } from "@/lib/format";
import { simTime } from "@/lib/live";

const NAV = [
  { href: "/", label: "Live Map", icon: MapIcon },
  { href: "/corridors", label: "Corridors", icon: RouteIcon },
  { href: "/routes", label: "Route Health", icon: Activity },
  { href: "/network", label: "Network", icon: Network },
  { href: "/alerts", label: "Alerts", icon: Bell },
  { href: "/pipeline", label: "Pipeline", icon: Workflow },
  { href: "/about", label: "About", icon: Info },
] as const;

function isActive(pathname: string, href: string): boolean {
  return href === "/" ? pathname === "/" : pathname.startsWith(href);
}

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  return (
    <div className="flex h-full flex-col md:flex-row">
      <Sidebar pathname={pathname} />
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        <TopBar />
        <main id="main" className="relative min-h-0 flex-1 overflow-y-auto">
          {children}
        </main>
        <MobileNav pathname={pathname} />
      </div>
      <AlertToasts />
    </div>
  );
}

function Logo() {
  return (
    <div className="flex items-center gap-2.5">
      <div className="grid h-8 w-8 place-items-center rounded-lg bg-accent/15 text-accent">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
          <path d="M2 12h4l3-8 4 16 3-8h6" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </div>
      <div className="leading-tight">
        <div className="text-sm font-semibold">Namma Transit</div>
        <div className="text-[11px] text-muted">Pulse · BMTC</div>
      </div>
    </div>
  );
}

function Sidebar({ pathname }: { pathname: string }) {
  return (
    <nav
      aria-label="Main"
      className="hidden w-56 shrink-0 flex-col border-r border-border bg-card md:flex"
    >
      <div className="px-4 py-4">
        <Logo />
      </div>
      <ul className="flex-1 space-y-0.5 px-2">
        {NAV.map(({ href, label, icon: Icon }) => {
          const active = isActive(pathname, href);
          return (
            <li key={href}>
              <Link
                href={href}
                aria-current={active ? "page" : undefined}
                className={clsx(
                  "flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm transition-colors",
                  active ? "bg-card-2 font-medium text-fg" : "text-muted hover:bg-card-2 hover:text-fg",
                )}
              >
                <Icon size={16} className={active ? "text-accent" : undefined} />
                {label}
              </Link>
            </li>
          );
        })}
      </ul>
      <div className="border-t border-border px-4 py-3 text-[11px] leading-relaxed text-subtle">
        GPS is simulated. Timetables from the unofficial{" "}
        <a className="underline hover:text-muted" href="https://github.com/Vonter/bmtc-gtfs" target="_blank" rel="noreferrer">
          Vonter/bmtc-gtfs
        </a>{" "}
        feed.
      </div>
    </nav>
  );
}

function MobileNav({ pathname }: { pathname: string }) {
  return (
    <nav aria-label="Main" className="flex shrink-0 border-t border-border bg-card md:hidden">
      {NAV.filter((n) => n.href !== "/about").map(({ href, label, icon: Icon }) => {
        const active = isActive(pathname, href);
        return (
          <Link
            key={href}
            href={href}
            aria-current={active ? "page" : undefined}
            className={clsx(
              "flex flex-1 flex-col items-center gap-0.5 py-2 text-[10px]",
              active ? "text-accent" : "text-muted",
            )}
          >
            <Icon size={18} />
            <span className="truncate">{label.split(" ")[0]}</span>
          </Link>
        );
      })}
    </nav>
  );
}

function GithubMark() {
  return (
    <svg viewBox="0 0 16 16" width="16" height="16" fill="currentColor" aria-hidden>
      <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z" />
    </svg>
  );
}

function useNow(intervalMs: number): Date | null {
  const [now, setNow] = useState<Date | null>(null);
  useEffect(() => {
    const tick = () => setNow(new Date());
    tick();
    const id = setInterval(tick, intervalMs);
    return () => clearInterval(id);
  }, [intervalMs]);
  return now;
}

function TopBar() {
  const store = useLiveStore();
  useLiveVersion();
  const now = useNow(1000);
  const { theme, toggle } = useTheme();
  const cond = store.state.conditions;
  const sim = simTime(store.state);
  const stale = store.status === "live" && now !== null && now.getTime() - store.lastFrameMs > STALE_AFTER_MS;
  const status = stale ? "stale" : store.status;

  return (
    <header className="flex h-12 shrink-0 items-center gap-3 border-b border-border bg-card px-3 md:px-4">
      <div className="md:hidden">
        <Logo />
      </div>
      <div className="flex items-center gap-2" role="status" aria-live="polite">
        <span
          className={clsx(
            "h-2 w-2 rounded-full",
            status === "live" && "live-dot bg-accent",
            status === "connecting" && "bg-amber",
            (status === "offline" || status === "stale") && "bg-red",
          )}
        />
        <span
          className={clsx(
            "text-xs font-semibold tracking-wider",
            status === "live" ? "text-accent" : status === "connecting" ? "text-amber" : "text-red",
          )}
        >
          {status === "live" ? "LIVE" : status === "connecting" ? "CONNECTING" : status === "stale" ? "NO DATA" : "OFFLINE"}
        </span>
      </div>

      <div className="hidden items-center gap-2 text-xs text-muted sm:flex">
        <span className="text-subtle">|</span>
        <span>Simulated</span>
        <span className="tabular font-mono text-fg">{sim ? formatIST(sim, false) : "–"}</span>
        {cond && (
          <span
            className="tabular rounded-md border border-border bg-card-2 px-1.5 py-0.5 font-mono text-[11px] text-fg"
            title="Simulated seconds per real second"
          >
            {cond.paused ? "paused" : speedLabel(store.observedSpeedup)}
          </span>
        )}
        {cond && cond.rain_mm_per_h > 0 && (
          <span className="flex items-center gap-1 rounded-md border border-blue/30 bg-blue/10 px-1.5 py-0.5 text-[11px] text-blue">
            <CloudRain size={12} /> {cond.rain_mm_per_h} mm/h
          </span>
        )}
      </div>

      <div className="ml-auto flex items-center gap-1">
        <div className="mr-2 hidden text-right sm:block">
          <div className="tabular font-mono text-sm leading-none">{now ? formatIST(now) : "--:--:--"}</div>
          <div className="text-[10px] uppercase tracking-wider text-subtle">IST</div>
        </div>
        <button
          type="button"
          onClick={toggle}
          aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
          className="grid h-8 w-8 place-items-center rounded-lg text-muted hover:bg-card-2 hover:text-fg"
        >
          {theme === "dark" ? <Sun size={16} /> : <Moon size={16} />}
        </button>
        <a
          href={REPO_URL}
          target="_blank"
          rel="noreferrer"
          aria-label="Source code on GitHub"
          className="grid h-8 w-8 place-items-center rounded-lg text-muted hover:bg-card-2 hover:text-fg"
        >
          <GithubMark />
        </a>
      </div>
    </header>
  );
}

/**
 * Speed badge text, measured from simulated vs real time. The control topic cannot tell us:
 * the simulator's start-up --speedup never reaches it, and its default reads as 1x.
 */
function speedLabel(observed: number | null): string {
  return observed != null ? `${observed}×` : "…";
}
