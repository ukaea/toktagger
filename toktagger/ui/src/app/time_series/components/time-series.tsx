"use client";
import { MultiVariateTimeSeriesData, TimeSeriesData } from "@/types";
import { BaseTimeSeriesPlot } from "@/app/components/plots/base-plot";
import { TimeSeriesProvider } from "@/app/contexts/TimeSeriesContext";
import { TimeRegion } from "@/app/components/tools/timeRegion";
import "react-contexify/ReactContexify.css";

import {
  applyGlobalStyle,
  arrayMax,
  arrayMin,
  assignStackedYAxes,
  buildStackedYAxesLayout,
} from "@/app/utils";
import { useEffect, useState } from "react";
import { TimePoint } from "@/app/components/tools/timePoint";
import {
  LEGACY_PANEL_ID,
  usePanelData,
  usePlotId,
} from "@/app/contexts/PanelDataContext";
import { useFigureHeight } from "@/app/contexts/PanelHeightContext";
import { Flex, View } from "@adobe/react-spectrum";

export const TimeSeriesView = () => {
  const { data, panel } = usePanelData();
  // A multi-panel time series panel shows only the annotations of its own signals.
  const shownSignals =
    panel.id !== LEGACY_PANEL_ID && panel.kind === "time_series"
      ? panel.signals
      : null;
  const figureHeight = useFigureHeight(0.9);
  const plotId = usePlotId("TimesSeriesView");

  const [plotData, setPlotData] = useState<Partial<Plotly.PlotData>[]>([]);

  const viewData = data as MultiVariateTimeSeriesData | null;

  // Tracked as state so the plot restyles live when the OS theme changes.
  const [isDarkMode, setIsDarkMode] = useState(
    () => window.matchMedia("(prefers-color-scheme: dark)").matches,
  );
  useEffect(() => {
    const query = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = (event: MediaQueryListEvent) =>
      setIsDarkMode(event.matches);
    query.addEventListener("change", onChange);
    return () => query.removeEventListener("change", onChange);
  }, []);

  useEffect(() => {
    if (!viewData) return;

    const plotData: Partial<Plotly.PlotData>[] = Object.entries(
      viewData.values,
    ).map(([key, value]: [string, TimeSeriesData | null]) => {
      return {
        name: key,
        x: value?.time ?? [],
        y: value?.values ?? [],
        mode: "lines",
      };
    });

    setPlotData(assignStackedYAxes(plotData));
  }, [data, viewData]);

  let maxTime = -Infinity;
  let minTime = Infinity;

  for (const trace of plotData) {
    const xData = trace.x as number[];
    if (xData && xData.length > 0) {
      const traceMax = arrayMax(xData);
      const traceMin = arrayMin(xData);
      if (traceMax > maxTime) maxTime = traceMax;
      if (traceMin < minTime) minTime = traceMin;
    }
  }

  const yAxesLayout = buildStackedYAxesLayout(
    plotData.map((trace) => trace.name ?? ""),
  );

  const plotLayout: Partial<Plotly.Layout> = applyGlobalStyle(
    {
      uirevision: "true",
      //grid: { rows: 1, columns: 1, pattern: "independent" },
      dragmode: "pan",
      autosize: true,
      height: figureHeight,
      xaxis: {
        minallowed: minTime,
        maxallowed: maxTime,
        range: [minTime, maxTime],
        fixedrange: false,
        autorange: false,
        rangeslider: { visible: true, thickness: 0.1 },
        title: {
          text: "Time [s]",
          font: {
            family: "Courier New, monospace",
            size: 12,
            color: "#7f7f7f",
          },
        },
      },
      ...yAxesLayout,
    },
    isDarkMode,
  );

  if (!viewData) {
    return null;
  }

  return (
    <View width="100%">
      <Flex justifyContent="center" alignItems="center">
        <TimeSeriesProvider shownSignals={shownSignals}>
          <Flex direction="column" flex gap="size-200">
            <BaseTimeSeriesPlot
              plotId={plotId}
              plotConfig={{ data: plotData, layout: plotLayout }}
              linkTime
            >
              <TimeRegion />
              <TimePoint />
            </BaseTimeSeriesPlot>
          </Flex>
        </TimeSeriesProvider>
      </Flex>
    </View>
  );
};
