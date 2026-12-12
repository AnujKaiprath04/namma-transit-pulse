"use client";

/**
 * Minimal ECharts wrapper.
 *
 * Why not a wrapper library: this registers only the chart types the dashboard uses (keeping
 * the bundle small), resizes with its container, and re-themes when light mode toggles.
 */

import { BarChart, HeatmapChart, LineChart, ScatterChart } from "echarts/charts";
import {
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  TooltipComponent,
  VisualMapComponent,
} from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { useEffect, useRef } from "react";

import { useTheme, type Theme } from "@/components/providers";

echarts.use([
  BarChart,
  HeatmapChart,
  LineChart,
  ScatterChart,
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  TooltipComponent,
  VisualMapComponent,
  CanvasRenderer,
]);

export type ChartOption = echarts.EChartsCoreOption;

export const CHART_COLORS: Record<Theme, { fg: string; muted: string; grid: string; card: string; border: string }> = {
  dark: { fg: "#e6edf3", muted: "#8a949e", grid: "#1f2933", card: "#121821", border: "#1f2933" },
  light: { fg: "#0f1720", muted: "#5b6672", grid: "#e6ebf0", card: "#ffffff", border: "#dde3ea" },
};

/** Axis, tooltip and text defaults matching the dashboard theme. */
export function baseOption(theme: Theme): ChartOption {
  const c = CHART_COLORS[theme];
  const axis = {
    axisLine: { lineStyle: { color: c.grid } },
    axisTick: { show: false },
    axisLabel: { color: c.muted, fontSize: 11 },
    splitLine: { lineStyle: { color: c.grid } },
    nameTextStyle: { color: c.muted, fontSize: 11 },
  };
  return {
    backgroundColor: "transparent",
    textStyle: { fontFamily: "Inter Variable, system-ui, sans-serif", color: c.fg },
    grid: { left: 48, right: 16, top: 24, bottom: 32, containLabel: false },
    tooltip: {
      backgroundColor: c.card,
      borderColor: c.border,
      textStyle: { color: c.fg, fontSize: 12 },
      extraCssText: "box-shadow: 0 6px 20px rgb(0 0 0 / 0.25); border-radius: 8px;",
    },
    // Hidden unless a chart has several series and turns it on with `show: true`.
    legend: { show: false, textStyle: { color: c.muted, fontSize: 11 }, icon: "roundRect", itemWidth: 10, itemHeight: 10 },
    xAxis: axis,
    yAxis: axis,
  };
}

export function Chart({
  option,
  height = 260,
  label,
  onClick,
}: {
  option: ChartOption;
  height?: number;
  label: string;
  onClick?: (params: { dataIndex: number; seriesIndex?: number; value?: unknown }) => void;
}) {
  const el = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const { theme } = useTheme();

  useEffect(() => {
    if (!el.current) return;
    const inst = echarts.init(el.current, undefined, { renderer: "canvas" });
    chart.current = inst;
    const ro = new ResizeObserver(() => inst.resize());
    ro.observe(el.current);
    return () => {
      ro.disconnect();
      inst.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    chart.current?.setOption(option, { notMerge: true });
  }, [option, theme]);

  useEffect(() => {
    const inst = chart.current;
    if (!inst || !onClick) return;
    const handler = (p: unknown) => onClick(p as { dataIndex: number; seriesIndex?: number; value?: unknown });
    inst.on("click", handler);
    return () => {
      inst.off("click", handler);
    };
  }, [onClick]);

  return <div ref={el} role="img" aria-label={label} style={{ height, width: "100%" }} />;
}
