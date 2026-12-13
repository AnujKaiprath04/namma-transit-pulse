"use client";

/**
 * App-wide providers: data cache, theme, the shared live feed, and "fly the map here" requests
 * (the Alerts page sets one, then the Live Map consumes it).
 */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";

import { LiveStore } from "@/components/live/live-store";

// ------------------------------------------------------------------ theme
export type Theme = "dark" | "light";

const ThemeContext = createContext<{ theme: Theme; toggle: () => void }>({
  theme: "dark",
  toggle: () => {},
});

export function useTheme() {
  return useContext(ThemeContext);
}

function readTheme(): Theme {
  return document.documentElement.classList.contains("light") ? "light" : "dark";
}

function subscribeTheme(cb: () => void): () => void {
  const obs = new MutationObserver(cb);
  obs.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
  return () => obs.disconnect();
}

// ------------------------------------------------------------------ focus requests
export interface FocusRequest {
  lon: number;
  lat: number;
  zoom?: number;
  alertId?: string;
  routeId?: string | null;
  /** With routeId and no alertId: select that route on the Live Map and fit to it. */
  routeShortName?: string;
  at: number;
}

const FocusContext = createContext<{
  focus: FocusRequest | null;
  requestFocus: (f: Omit<FocusRequest, "at">) => void;
  clearFocus: () => void;
}>({ focus: null, requestFocus: () => {}, clearFocus: () => {} });

export function useFocus() {
  return useContext(FocusContext);
}

// ------------------------------------------------------------------ live
const LiveContext = createContext<LiveStore | null>(null);

export function useLiveStore(): LiveStore {
  const store = useContext(LiveContext);
  if (!store) throw new Error("useLiveStore outside <Providers>");
  return store;
}

/** Re-renders the caller once per WebSocket frame (not per animation frame). */
export function useLiveVersion(): number {
  const store = useLiveStore();
  return useSyncExternalStore(store.subscribe, store.getVersion, () => 0);
}

export function Providers({ children }: { children: ReactNode }) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: { retry: 1, refetchOnWindowFocus: false, staleTime: 5_000 },
        },
      }),
  );
  const [store] = useState(() => new LiveStore());
  const [focus, setFocus] = useState<FocusRequest | null>(null);

  useEffect(() => {
    store.start();
    return () => store.stop();
  }, [store]);

  const theme = useSyncExternalStore(subscribeTheme, readTheme, () => "dark" as Theme);
  const toggle = useCallback(() => {
    const next: Theme = readTheme() === "light" ? "dark" : "light";
    document.documentElement.classList.toggle("light", next === "light");
    try {
      localStorage.setItem("ntp-theme", next);
    } catch {
      /* private mode: theme just isn't remembered */
    }
  }, []);

  const focusValue = useMemo(
    () => ({
      focus,
      requestFocus: (f: Omit<FocusRequest, "at">) => setFocus({ ...f, at: Date.now() }),
      clearFocus: () => setFocus(null),
    }),
    [focus],
  );

  return (
    <QueryClientProvider client={queryClient}>
      <ThemeContext.Provider value={{ theme, toggle }}>
        <LiveContext.Provider value={store}>
          <FocusContext.Provider value={focusValue}>{children}</FocusContext.Provider>
        </LiveContext.Provider>
      </ThemeContext.Provider>
    </QueryClientProvider>
  );
}
