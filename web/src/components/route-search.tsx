"use client";

/** Route picker with keyboard support: type "500d", arrow keys to move, Enter to pick. */

import clsx from "clsx";
import { Search, X } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";

import { useRouteSearch, type RouteSummary } from "@/lib/api";

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const id = setTimeout(() => setV(value), ms);
    return () => clearTimeout(id);
  }, [value, ms]);
  return v;
}

export function RouteSearch({
  selected,
  onSelect,
  placeholder = "Search a route, e.g. 500d or Silk Board",
  className,
}: {
  selected: { route_id: string; route_short_name: string } | null;
  onSelect: (r: RouteSummary | null) => void;
  placeholder?: string;
  className?: string;
}) {
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const term = useDebounced(text, 200);
  const { data, isFetching, isError } = useRouteSearch(term, 8);
  const listId = useId();
  const box = useRef<HTMLDivElement>(null);
  const results = open && term.trim() ? (data ?? []) : [];

  useEffect(() => {
    const onDoc = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, []);

  const pick = (r: RouteSummary) => {
    onSelect(r);
    setText("");
    setOpen(false);
  };

  return (
    <div ref={box} className={clsx("relative", className)}>
      <div className="flex h-10 items-center gap-2 rounded-xl border border-border bg-card px-3 shadow-lg shadow-black/20">
        <Search size={16} className="shrink-0 text-subtle" />
        {selected && !text ? (
          <span className="flex min-w-0 flex-1 items-center gap-2">
            <span className="truncate font-mono text-sm font-semibold">{selected.route_short_name}</span>
          </span>
        ) : null}
        <input
          role="combobox"
          aria-expanded={results.length > 0}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-label="Search routes"
          value={text}
          placeholder={selected ? "" : placeholder}
          onChange={(e) => {
            setText(e.target.value);
            setOpen(true);
            setActive(0);
          }}
          onFocus={() => setOpen(true)}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") {
              e.preventDefault();
              setActive((a) => Math.min(a + 1, results.length - 1));
            } else if (e.key === "ArrowUp") {
              e.preventDefault();
              setActive((a) => Math.max(a - 1, 0));
            } else if (e.key === "Enter" && results[active]) {
              pick(results[active]);
            } else if (e.key === "Escape") {
              setOpen(false);
              setText("");
            }
          }}
          className={clsx(
            "h-full min-w-0 bg-transparent text-sm outline-none placeholder:text-subtle",
            selected && !text ? "w-6 flex-none" : "flex-1",
          )}
        />
        {(selected || text) && (
          <button
            type="button"
            aria-label="Clear route"
            onClick={() => {
              setText("");
              onSelect(null);
            }}
            className="shrink-0 text-subtle hover:text-fg"
          >
            <X size={16} />
          </button>
        )}
      </div>
      {open && term.trim() && (
        <ul
          id={listId}
          role="listbox"
          className="absolute left-0 right-0 top-11 z-30 max-h-80 overflow-y-auto rounded-xl border border-border bg-card py-1 shadow-xl shadow-black/30"
        >
          {isError && <li className="px-3 py-2 text-xs text-red">Search failed</li>}
          {!isError && results.length === 0 && (
            <li className="px-3 py-2 text-xs text-muted">{isFetching ? "Searching…" : "No routes match"}</li>
          )}
          {results.map((r, i) => (
            <li
              key={r.route_id}
              role="option"
              aria-selected={i === active}
              onMouseEnter={() => setActive(i)}
              onMouseDown={(e) => {
                e.preventDefault();
                pick(r);
              }}
              className={clsx("cursor-pointer px-3 py-2", i === active && "bg-card-2")}
            >
              <div className="flex items-baseline gap-2">
                <span className="font-mono text-sm font-semibold">{r.route_short_name}</span>
                <span className="tabular ml-auto shrink-0 text-[11px] text-subtle">
                  {r.trips_per_weekday ?? 0} trips/day
                </span>
              </div>
              <div className="truncate text-xs text-muted">{r.route_long_name}</div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
