# ADR 0007: Dashboard

**Status:** accepted (2026-12-13)

## Stack

Next.js (App Router) with TypeScript, Tailwind, MapLibre GL for the basemap and deck.gl for
data layers, ECharts for charts. MapLibre needs no token and renders the free CARTO styles;
deck.gl draws 300+ rotated bus icons, H3 hexagons and route lines on the GPU and sits on the
MapLibre map as a control (`MapboxOverlay`), so both share one camera. ECharts covers heatmaps,
dual-axis and time charts with one theme object, which matches dark and light mode.

## Live data path

The API pushes a snapshot, then diffs, over one WebSocket. The browser keeps them in a plain
store outside React and animates from it, because 300 buses in React state at 60 fps would
re-render the whole tree. REST data (routes, marts, pipeline status) goes through TanStack
Query with per-endpoint refresh intervals.

Bus positions are linearly interpolated between updates, over the gap between the last two
updates (clamped to 1-15 s), so motion looks continuous at any simulator speed. No trails:
they add clutter without adding information at city zoom.

## Types from the API

`api/openapi.json` is committed and the TypeScript types are generated from it. A test on the
API side fails if the file is stale, and CI regenerates the types and fails on any diff, so a
model change cannot silently break the dashboard.

## Rendering

Pages are thin Server Components; map and chart views load client-side only. There is nothing
for a crawler to index on a live operations screen, and it keeps `window`-dependent libraries
out of the server bundle. The About page is fully static.

## Honest UI

The sidebar footer and the About page say that GPS is simulated and the timetable is unofficial.
Empty states explain which `make` target fills them, so a fresh clone never shows a blank card.
