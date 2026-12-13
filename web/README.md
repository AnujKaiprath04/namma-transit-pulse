# Dashboard

Next.js 16 (App Router, TypeScript strict), Tailwind 4, MapLibre GL + deck.gl for maps, ECharts
for charts, TanStack Query for REST data and one shared WebSocket for live buses and alerts.

| Page | Path | Reads |
|---|---|---|
| Live Map | `/` | WebSocket `/ws/live`, `/network/summary`, `/routes/{id}`, `/whatif` |
| Corridors | `/corridors` | `/corridors`, `/corridors/{id}/heatmap`, `/corridors/speed` |
| Route Health | `/routes?route=<route_id>` | `/routes/{id}`, `/routes/{id}/headways`, `/vehicles/live`, `/alerts` |
| Network | `/network` | `/network/stats`, `/stops/frequency` |
| Alerts | `/alerts` | `/alerts` plus new alerts from the WebSocket |
| Pipeline | `/pipeline` | `/pipeline/status`, `/health` |
| About | `/about` | nothing (static) |

## Run it

```bash
make api        # the API on :8000 (and Postgres, Kafka)
make web        # production image on http://localhost:3000
# or, with hot reload (Node 22):
make web-dev
```

`make web-check` runs what CI runs: ESLint, `tsc`, Vitest and a production build.

## Configuration

`NEXT_PUBLIC_*` values are baked in at build time.

| Variable | Default | Meaning |
|---|---|---|
| `NEXT_PUBLIC_API_URL` | empty | API base URL. Empty means the page's own host on `NEXT_PUBLIC_API_PORT`, so one image works on localhost and on a LAN IP. |
| `NEXT_PUBLIC_API_PORT` | `8000` | Port used when the URL is empty. |
| `NEXT_PUBLIC_MAP_STYLE_DARK` / `_LIGHT` | CARTO Dark Matter / Positron | MapLibre style URLs. `/map-style-offline.json` is a plain background for offline work. |

## How the live map stays smooth

- **Live state lives outside React.** `LiveStore` (`src/components/live/live-store.ts`) owns the
  WebSocket, applies snapshot and diff frames, and bumps a version number. React reads it with
  `useSyncExternalStore`, so a frame does not re-render the page.
- **Buses glide between updates.** Each bus keeps where it was, where it is going and when; a
  `requestAnimationFrame` loop interpolates position and bearing (shortest arc) and rebuilds
  only the deck.gl bus layers. A jump over 2 km teleports instead of sliding across the city.
- **The speed badge is measured.** Simulated time against real time over the last 90 s,
  snapped to the nearest preset, because the simulator's start-up speed never reaches the API.
- **Map pages skip server rendering.** MapLibre and deck.gl need `window`, so map pages load
  through `next/dynamic` with `ssr: false` (`src/components/client-only.tsx`).
- **MapLibre's worker is copied into `public/vendor/`** before dev and build (Turbopack does
  not emit it), and `setWorkerUrl` points MapLibre at it.

## Screenshots and demo GIF

`make screenshots` (from the repo root, with `make live` running) runs
`scripts/capture.mjs`: Playwright opens every page at 1440 x 900, 2x, in dark mode, plus the
live map in light mode, with a route selected, and on a phone, then records the live map and
turns it into `docs/media/demo.gif` with ffmpeg. Point it at a deployment with
`make screenshots SHOT_URL=http://<host>`.

## API types

`src/lib/api-schema.ts` is generated from `api/openapi.json`; do not edit it by hand.
After changing an API model run `make api-types` (CI fails if the two drift apart).

## Layout

```
src/app/                 routes (thin Server Components) and global CSS / theme
src/components/          shell, providers, UI primitives, chart wrapper, one folder per page
src/lib/                 API client and hooks, live-state logic, formatting (unit tested)
scripts/                 copy-maplibre-worker.mjs
```
