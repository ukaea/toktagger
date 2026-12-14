"use client";
import {
  PlotlyHTMLElement,
  PlotData,
  Layout,
  Config,
  react,
  relayout,
  PlotRelayoutEvent,
  PlotSelectionEvent,
  purge,
  PlotMouseEvent,
} from "plotly.js";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  useTimeSeriesActions,
  useTimeSeriesState,
} from "@/app/contexts/TimeSeriesContext";
import {
  ExtendedPlotlyHTMLElement,
  SelectionRange,
  TimeSeriesAnnotationPoint,
  TimeSeriesAnnotationType,
} from "@/types";
import React from "react";
import { arrayMax, arrayMin } from "@/app/utils";
import { ToastQueue } from "@adobe/react-spectrum";
import {
  sameWindow,
  useLinkedTimeAxis,
  xRangeFromRelayout,
} from "./linked-time";
import { usePanelHeight } from "@/app/contexts/PanelHeightContext";

// Plotly's default margins leave little room for data in a small grid cell.
const PANEL_MARGIN: Partial<Layout["margin"]> = { l: 60, r: 20, t: 30, b: 40 };

const DEFAULT_PLOTLY_CONFIG: Partial<Config> = {
  modeBarButtons: [
    ["toImage", "zoom2d", "select2d", "pan2d", "autoScale2d", "resetScale2d"],
  ],
  displaylogo: false,
  displayModeBar: true,
  scrollZoom: true,
  responsive: true,
};

// The typing for plotly's selection relayout is not great - this avoids errors and ensures the correct object is used
const EMPTY_PLOTLY_SELECTION = { selections: [] } as Partial<Layout>;
// Plotly also accepts dotted attribute paths (e.g. "xaxis.range"), which Layout does not declare.
type RelayoutUpdate = Partial<Layout> & Record<string, unknown>;

interface PlotConfiguration {
  data: Partial<PlotData>[];
  layout: Partial<Layout>;
  config?: Partial<Config>;
}

type InjectedProps = {
  plotId: string;
  plotReady: boolean;
};

type TimeSeriesPlotProps = {
  plotId?: string;
  plotConfig: PlotConfiguration;
  rescaleOnZoom?: boolean;
  ariaLabel?: string;
  // Hides the hover tooltip while drawing (Ctrl held) so it doesn't obscure the shape.
  muteHoverWhileDrawing?: boolean;
  // Restricts which tools can draw on this plot (all by default), for plots whose x-axis is not time.
  tools?: TimeSeriesAnnotationType[];
  // "x" selects on time alone (y spans other units); "none" for plots whose x-axis is not time.
  selection?: "xy" | "x" | "none";
  onXRangeChange?: (range: [number, number] | null) => void;
  // Follows and drives the shared workspace time window; only for plots whose x-axis is time.
  linkTime?: boolean;
  onPointClick?: (event: PlotMouseEvent) => void;
  children:
    | React.ReactElement<InjectedProps>
    | React.ReactElement<InjectedProps>[];
};

export const BaseTimeSeriesPlot = ({
  plotId: externalId,
  plotConfig: { data, layout, config = DEFAULT_PLOTLY_CONFIG },
  rescaleOnZoom = true,
  ariaLabel = "time-series",
  muteHoverWhileDrawing = false,
  tools,
  selection: selectionMode = "xy",
  onXRangeChange,
  linkTime = false,
  onPointClick,
  children,
}: TimeSeriesPlotProps) => {
  const [plotReady, setPlotReady] = useState(false);

  const {
    createAnnotation,
    addAnnotation,
    triggerUpdate,
    findSelectedAnnotations,
    setOngoingAction,
    setFocusXRange,
  } = useTimeSeriesActions();
  const {
    activeAnnotationTool,
    toolingCallbacks,
    isDrawing,
    ongoingAction,
    editMode,
    focusXRange,
  } = useTimeSeriesState();

  const isDraggingRef = useRef(false);
  const panelHeight = usePanelHeight();
  const fittedLayout = useMemo(
    () => (panelHeight === null ? layout : { ...layout, margin: PANEL_MARGIN }),
    [layout, panelHeight],
  );
  const allowRelayout = useRef(true);
  const plotRef = useRef<HTMLDivElement>(null);
  const lastXRangeRef = useRef<[number, number] | null>(null);
  const lastHoverTime = useRef(0);
  const lockedSubplotElementRef = useRef<HTMLElement | null>(null); // used to track which subplot an annotation was started on

  const plotId = externalId || "time-series";
  const drawingTool =
    activeAnnotationTool &&
    toolingCallbacks.has(activeAnnotationTool.type) &&
    (!tools || tools.includes(activeAnnotationTool.type))
      ? activeAnnotationTool
      : null;

  if (!isDrawing) isDraggingRef.current = false;

  const publishTimeWindow = useLinkedTimeAxis(plotId, plotReady, linkTime);
  const publishTimeWindowRef = useRef(publishTimeWindow);
  useEffect(() => {
    publishTimeWindowRef.current = publishTimeWindow;
  });

  useEffect(() => {
    const plot = document.getElementById(plotId) as PlotlyHTMLElement;
    if (!plot) {
      console.warn(
        "Base plot element could not be located, skipping plot render",
      );
      return;
    }

    const overplots: string[] = []; // store IDs of overplots to allow D3 to draw on subplots

    const generateOverplots = (plot: PlotlyHTMLElement) => {
      // Get all subplot elements and extract the subplot name (xy for example) from the class list
      const subplots = plot.querySelectorAll(".subplot");
      const subplotNames = [...subplots].map((el) =>
        [...el.classList].find((cls) => cls !== "subplot"),
      );

      // For each subplot identified generate a D3 overplot with the subplot name appended so that tooling can reference it
      subplotNames.forEach((coordinateSystem) => {
        // Find subplot if it exists
        const subplot = plot
          .querySelector(`.subplot.${coordinateSystem}`)
          ?.querySelector(".overplot")
          ?.querySelector(`.${coordinateSystem}`) as HTMLElement;
        if (!subplot) {
          console.error("Cannot locate plotly subplot");
          return;
        }

        // ensure only one custom overlay group is present
        if (!subplot.querySelector(`.${plotId}-overplot-${coordinateSystem}`)) {
          const svg = document.createElementNS(
            "http://www.w3.org/2000/svg",
            "g",
          );
          svg.setAttribute("class", `${plotId}-overplot-${coordinateSystem}`);
          svg.setAttribute("fill", "none");
          subplot.appendChild(svg);
          overplots.push(`${plotId}-overplot-${coordinateSystem}`); // Store overplots for removal
        }
      });

      // Use setTimeout to ensure DOM has fully updated before signaling ready
      setPlotReady(true);
      // Tools may have drawn into the overlays this re-render just replaced.
      triggerUpdate();
    };

    // Sets the y axis range required for the current x range for each subplot
    const rescale = (x0?: number, x1?: number) => {
      const plot = document.getElementById(plotId) as Plotly.PlotlyHTMLElement;
      if (!plot) {
        return;
      }

      if (!allowRelayout.current) return; // Prevents relayout triggering itself

      if (data.length === 0) {
        return;
      }
      allowRelayout.current = false;

      // If no x range is passed, then the min/max is used
      if (!x0) {
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        x0 = (plot as any)._fullData[0]._extremes.x.min[0].val as number;
      }
      if (!x1) {
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        x1 = (plot as any)._fullData[0]._extremes.x.max[0].val as number;
      }

      let configUpdate = {};

      // Ensure each data set is handled (ensures all subplots are zoomed correctly)
      data.forEach((dataSet) => {
        let yAxisID = "";

        if (dataSet.yaxis) {
          // Find the y axis ID relating to this subplot
          const locatedID = dataSet.yaxis.match(/y(.*)$/)?.[1];
          if (locatedID) {
            yAxisID = locatedID;
          }
        }

        const xArray = (dataSet as PlotData).x as number[];
        const yArray = (dataSet as PlotData).y as number[];

        // Find min and max y data values
        const yValues: number[] = [];
        for (let i = 0; i < xArray.length; i++) {
          const xVal = xArray[i];
          if (xVal >= x0 && xVal <= x1) {
            yValues.push(yArray[i]);
          }
        }

        if (yValues.length > 0) {
          const yMin = arrayMin(yValues);
          const yMax = arrayMax(yValues);
          const offset = 0.1 * (yMax - yMin); // 10 % offset

          configUpdate = {
            ...configUpdate,
            [`yaxis${yAxisID}.range`]: [yMin - offset, yMax + offset],
          };
        }
      });

      relayout(plot, configUpdate);

      // Debounce the relayout calls
      setTimeout(() => {
        allowRelayout.current = true;
      }, 100);
    };

    const relayoutHandler = (eventData: PlotRelayoutEvent) => {
      const xRange = xRangeFromRelayout(eventData);
      if (xRange !== undefined) {
        // Skip repeats so listeners don't rebuild their plots for an unchanged window.
        if (!sameWindow(xRange, lastXRangeRef.current)) {
          lastXRangeRef.current = xRange;
          onXRangeChange?.(xRange);
        }
        publishTimeWindowRef.current(xRange);
      }
      if (rescaleOnZoom) {
        // This makes use of the first graph displayed but this should be fine
        if (Array.isArray(xRange)) {
          rescale(xRange[0], xRange[1]);
        } else if (
          Object.keys(eventData).some((key) => key.startsWith("xaxis"))
        ) {
          rescale(); // Handle other updates like auto-scale button (e.g. xaxis.autorange: true)
        }
      }
      triggerUpdate();
    };

    const initGraph = async () => {
      react(plot, data, fittedLayout, config).then(generateOverplots);

      plot.removeAllListeners("plotly_relayout"); // remove any existing listeners
      plot.removeAllListeners("plotly_selected");
      plot.removeAllListeners("plotly_click");
      plot.on("plotly_relayout", relayoutHandler);
      if (onPointClick) plot.on("plotly_click", onPointClick);
    };
    initGraph();

    return () => {
      // cleanup on unmount / Fast-Refresh
      overplots.forEach((overplot) => {
        plot?.querySelector(`.${overplot}`)?.remove(); // remove custom overlay group
      });
      setPlotReady(false); // reset ready state
    };
  }, [
    config,
    data,
    fittedLayout,
    plotId,
    rescaleOnZoom,
    onXRangeChange,
    onPointClick,
    triggerUpdate,
  ]);

  useEffect(() => {
    if (!plotReady || selectionMode === "none") {
      // Plot may not have loaded yet - this will rerun after loading
      return;
    }

    const plot = document.getElementById(plotId) as PlotlyHTMLElement;

    if (!plot) {
      console.error("Could not locate plot to set selection listener");
      return;
    }

    const onSelection = (eventData: PlotSelectionEvent) => {
      if (eventData?.range) {
        if (!editMode) {
          ToastQueue.info(
            "Change to Edit Mode to select annotations - see help popup in annotation toolbar for more info",
            { timeout: 5000 },
          );
        }
        // Range is keyed by axis id (e.g. y2 on a second subplot), not always x/y.
        const range = eventData.range as unknown as Record<string, number[]>;
        const xRange =
          range[Object.keys(range).find((k) => k.startsWith("x")) ?? ""];
        const yRange =
          range[Object.keys(range).find((k) => k.startsWith("y")) ?? ""];

        if (xRange && yRange) {
          const selection: SelectionRange = {
            x: {
              low: Math.min(xRange[0], xRange[1]),
              high: Math.max(xRange[0], xRange[1]),
            },
            y:
              selectionMode === "x"
                ? undefined
                : {
                    low: Math.min(yRange[0], yRange[1]),
                    high: Math.max(yRange[0], yRange[1]),
                  },
          };
          findSelectedAnnotations(selection);
        }
      }
      relayout(plot, EMPTY_PLOTLY_SELECTION); // Immediately remove selection indicator
    };

    plot.on("plotly_selected", onSelection);

    return () => {
      plot.removeAllListeners("plotly_selected");
    };
  }, [editMode, findSelectedAnnotations, plotId, plotReady, selectionMode]);

  // The subplot lock whilst drawing is cleared once an action is no longer ongoing
  useEffect(() => {
    if (ongoingAction) return;
    lockedSubplotElementRef.current = null;
  }, [ongoingAction]);

  useEffect(() => {
    if (!plotReady) {
      // Plot may not have loaded yet - this will rerun after loading
      return;
    }

    const plot = document.getElementById(plotId) as ExtendedPlotlyHTMLElement;

    if (!plot) {
      console.error("Could not locate plot to set drag mode");
      return;
    }

    // Set directly rather than via config, since that would trigger a full replot
    plot._context.doubleClick = isDrawing ? false : "reset+autosize";

    if (isDrawing) {
      relayout(
        plot,
        muteHoverWhileDrawing
          ? { dragmode: false, hovermode: false }
          : { dragmode: false },
      );
      return;
    }

    relayout(
      plot,
      muteHoverWhileDrawing
        ? { dragmode: "pan", hovermode: "closest" }
        : { dragmode: "pan" },
    );
  }, [isDrawing, muteHoverWhileDrawing, plotId, plotReady]);

  useEffect(() => {
    if (!plotReady || !focusXRange) return;

    const plot = document.getElementById(plotId) as ExtendedPlotlyHTMLElement;
    if (!plot) {
      console.error("Could not locate plot to focus x range");
      return;
    }

    const [x0, x1] = focusXRange;
    const [viewStart, viewEnd] = plot._fullLayout.xaxis.range;
    // Keep the current zoom unless the annotation doesn't fit, then pad it to ~80% of the view
    const span = Math.max(viewEnd - viewStart, (x1 - x0) * 1.25);
    const centre = (x0 + x1) / 2;
    const update: RelayoutUpdate = {
      "xaxis.range": [centre - span / 2, centre + span / 2],
    };
    relayout(plot, update);

    setFocusXRange(null);
  }, [focusXRange, plotId, plotReady, setFocusXRange]);

  useEffect(() => {
    if (!plotReady) {
      // Plot may not have loaded yet - this will rerun after loading
      return;
    }
    const plot = document.getElementById(plotId) as PlotlyHTMLElement;
    if (!plot) {
      console.error("Could not locate plot to assign click handler");
      return;
    }

    function getClickData(
      event: MouseEvent,
      _plot: PlotlyHTMLElement,
      resolveAgainst?: HTMLElement | null, // This is used to ensure the annotation is resolved against the starting subplot
    ): TimeSeriesAnnotationPoint & { axisSize: { x: number; y: number } } {
      const plot = _plot as ExtendedPlotlyHTMLElement;
      let xaxis = plot._fullLayout.xaxis; // x-axis descriptor
      let yaxis = plot._fullLayout.yaxis; // y-axis descriptor

      const target = resolveAgainst ?? (event.target as HTMLElement); // If a resolve target is not set, the event target is used instead
      const bb = target.getBoundingClientRect();
      const relX = event.clientX - bb.left; // click X in pixels, relative to plot
      const relY = event.clientY - bb.top; // click Y in pixels, relative to plot

      const subplotId = target.dataset.subplot; // e.g. "x2y2"
      if (subplotId) {
        const m = subplotId.match(/^x(\d*)y(\d*)$/); // ['', '2', '2']
        // m[1]/m[2] hold numeric suffixes empty string -> primary axis
        if (m) {
          const suffixX = m[1] ?? ""; // '' -> xaxis
          const suffixY = m[2] ?? ""; // '' -> yaxis
          // Swap to subplot-specific axes if they exist
          xaxis = plot._fullLayout[`xaxis${suffixX}`] ?? plot._fullLayout.xaxis;
          yaxis = plot._fullLayout[`yaxis${suffixY}`] ?? plot._fullLayout.yaxis;
        }
      }
      // final catch-all fallback – runs whether or not we found a subplotId
      xaxis = xaxis ?? plot._fullLayout.xaxis;
      yaxis = yaxis ?? plot._fullLayout.yaxis;

      // Coordinates in data space
      const x = xaxis.p2d(relX); // data-space X at click
      const y = yaxis.p2d(relY); // data-space Y at click

      const axisSize = {
        x: Math.abs(xaxis.range[1] - xaxis.range[0]),
        y: Math.abs(yaxis.range[1] - yaxis.range[0]),
      };

      return { x, y, axisSize };
    }

    const draggableElements =
      plot.querySelectorAll<HTMLDivElement>(".nsewdrag");
    if (draggableElements.length === 0) {
      console.error("Could not locate drag element to assign click handler");
      return;
    }

    const handleContextMenu = (event: MouseEvent) => {
      event.preventDefault();
    };

    const handleCancelSelection = (event: PointerEvent) => {
      if (!event.ctrlKey) {
        findSelectedAnnotations(null);
      }
    };

    const startAnnotationCreation = (event: PointerEvent) => {
      if (event.ctrlKey) {
        if (!editMode) {
          ToastQueue.info(
            "Change to Edit Mode to draw annotations - see help popup in annotation toolbar for more info",
            { timeout: 5000 },
          );
          return;
        }
        if (drawingTool) {
          // If a subplot has not been locked yet (e.g the annotation has just started) the current subplot should be stored
          if (!lockedSubplotElementRef.current) {
            lockedSubplotElementRef.current =
              event.currentTarget as HTMLElement;
          }
          setOngoingAction(true);
          isDraggingRef.current = true;
          const clickLocation = getClickData(
            event,
            plot,
            lockedSubplotElementRef.current,
          );
          toolingCallbacks
            .get(drawingTool.type)
            ?.start(
              clickLocation.x,
              clickLocation.y,
              drawingTool.label,
              clickLocation.axisSize,
            );
        } else if (activeAnnotationTool) {
          ToastQueue.info(
            `${activeAnnotationTool.type} annotations cannot be drawn on this plot`,
            { timeout: 5000 },
          );
        } else {
          ToastQueue.info(
            "Select a tool to draw annotation - see help popup in annotation toolbar for more info",
            { timeout: 5000 },
          );
        }
      }
    };

    const updateAnnotation = (event: PointerEvent) => {
      if (drawingTool && isDraggingRef.current) {
        const clickLocation = getClickData(
          event,
          plot,
          lockedSubplotElementRef.current,
        );
        toolingCallbacks
          .get(drawingTool.type)
          ?.move(clickLocation.x, clickLocation.y);
      }
    };

    const hoverAnnotation = (event: PointerEvent) => {
      if (!drawingTool) return;
      const now = Date.now();
      if (now - lastHoverTime.current < 20) return;
      lastHoverTime.current = now;
      const clickLocation = getClickData(
        event,
        plot,
        lockedSubplotElementRef.current,
      );
      toolingCallbacks
        .get(drawingTool.type)
        ?.hover?.(clickLocation.x, clickLocation.y, clickLocation.axisSize);
    };

    const finishAnnotationCreation = (event: PointerEvent) => {
      isDraggingRef.current = false;
      // Subplot lock release is handled by the ongoingAction effect above -
      // for hover-based tools (e.g. polygon) the session continues past this pointerup
      if (drawingTool) {
        const clickLocation = getClickData(
          event,
          plot,
          lockedSubplotElementRef.current,
        );
        const callback = toolingCallbacks.get(drawingTool.type);

        // If hover behaviour is specified the callbacks should handle finishing the ongoing action
        if (!callback?.hover) {
          setOngoingAction(false);
        }
        callback?.end(clickLocation.x, clickLocation.y);
        return;
      }

      setOngoingAction(false); // Ensure this is always called even if the tool callback isn't found
    };

    // Double-click to finish a shape (e.g. close a polygon), same gating as starting one
    const doubleClickAnnotation = (event: MouseEvent) => {
      if (!event.ctrlKey || !editMode || !drawingTool) return;
      const clickLocation = getClickData(
        event,
        plot,
        lockedSubplotElementRef.current,
      );
      toolingCallbacks
        .get(drawingTool.type)
        ?.doubleClick?.(clickLocation.x, clickLocation.y);
    };

    draggableElements.forEach((element) => {
      element.addEventListener("contextmenu", handleContextMenu);
      element.addEventListener("pointerdown", handleCancelSelection);
      element.addEventListener("pointerdown", startAnnotationCreation);
      element.addEventListener("pointermove", hoverAnnotation);
      element.addEventListener("dblclick", doubleClickAnnotation);

      if (editMode) {
        element.addEventListener("pointermove", updateAnnotation);
        element.addEventListener("pointerup", finishAnnotationCreation);
      }
    });

    return () => {
      draggableElements.forEach((element) => {
        element.removeEventListener("contextmenu", handleContextMenu);
        element.removeEventListener("pointerdown", handleCancelSelection);
        element.removeEventListener("pointerdown", startAnnotationCreation);
        element.removeEventListener("pointermove", hoverAnnotation);
        element.removeEventListener("dblclick", doubleClickAnnotation);
        element.removeEventListener("pointermove", updateAnnotation);
        element.removeEventListener("pointerup", finishAnnotationCreation);
      });
    };
  }, [
    activeAnnotationTool,
    drawingTool,
    addAnnotation,
    createAnnotation,
    editMode,
    findSelectedAnnotations,
    plotId,
    plotReady,
    setOngoingAction,
    toolingCallbacks,
  ]);

  useEffect(() => {
    const plot = plotRef.current;
    // Plotly window listeners keep an unpurged graph alive; declared last to clean up after the other effects.
    return () => {
      if (plot) purge(plot);
    };
  }, []);

  return (
    <div
      className={
        panelHeight === null
          ? "w-full px-6 py-3 space-y-3 flex-col"
          : "w-full px-1 flex-col"
      }
    >
      {/* Div where plot is inserted */}
      <div
        id={plotId}
        ref={plotRef}
        className=""
        aria-label={ariaLabel}
        // Plotly's responsive autosize drops layout.height and measures this div, so it must carry the height.
        style={{ height: fittedLayout.height }}
      >
        <>
          {React.Children.map(children, (child) => {
            return React.isValidElement(child)
              ? React.cloneElement(child, {
                  plotId,
                  plotReady,
                })
              : child;
          })}
        </>
      </div>
    </div>
  );
};
