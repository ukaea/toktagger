"use client";
import {
  createContext,
  useCallback,
  useContext,
  useDeferredValue,
  useMemo,
  useState,
} from "react";
import { RadialProfileData } from "@/types";
import { arrayMax, arrayMin, getColorMapInterpolator } from "@/app/utils";

type RadialProfileContextType = {
  // Time range the radial plot shows slices for; null means the whole shot.
  timeWindow: [number, number] | null;
  setTimeWindow: (range: [number, number] | null) => void;
  // timeWindow, or the full time range of the profile when unset.
  effectiveTimeWindow: [number, number];
  visibleSlices: number[];
  sliceColor: (time: number) => string;
  // Index of the slice the user clicked to compare across subplots, if any.
  highlightedSlice: number | null;
  toggleHighlightedSlice: (index: number) => void;
};

const RadialProfileContext = createContext<
  RadialProfileContextType | undefined
>(undefined);

export const RadialProfileProvider = ({
  data,
  colorMap,
  children,
}: {
  data: RadialProfileData;
  colorMap?: string;
  children: React.ReactNode;
}) => {
  const [timeWindow, setTimeWindow] = useState<[number, number] | null>(null);
  const [highlightedSlice, setHighlightedSlice] = useState<number | null>(null);
  // Rebuilding the radial plot is slow, so it may lag behind a pan or zoom on the time plot.
  const deferredTimeWindow = useDeferredValue(timeWindow);

  const toggleHighlightedSlice = useCallback(
    (index: number) =>
      setHighlightedSlice((current) => (current === index ? null : index)),
    [],
  );

  const { timeRange, sliceColor } = useMemo(() => {
    const timeMin = data.time.length > 0 ? arrayMin(data.time) : 0;
    const timeMax = data.time.length > 0 ? arrayMax(data.time) : 0;
    const interpolate = getColorMapInterpolator(colorMap);
    const span = timeMax - timeMin || 1;
    const timeRange: [number, number] = [timeMin, timeMax];
    return {
      timeRange,
      // Skip the darkest end of the colormap so early slices stay visible on dark backgrounds.
      sliceColor: (time: number) =>
        interpolate(0.1 + (0.9 * (time - timeMin)) / span),
    };
  }, [data.time, colorMap]);

  const { effectiveTimeWindow, visibleSlices } = useMemo(() => {
    const range = deferredTimeWindow ?? timeRange;
    return {
      effectiveTimeWindow: range,
      visibleSlices: data.time.flatMap((time, index) =>
        time >= range[0] && time <= range[1] ? [index] : [],
      ),
    };
  }, [data.time, deferredTimeWindow, timeRange]);

  const value = useMemo<RadialProfileContextType>(
    () => ({
      timeWindow,
      setTimeWindow,
      effectiveTimeWindow,
      visibleSlices,
      sliceColor,
      highlightedSlice,
      toggleHighlightedSlice,
    }),
    [
      timeWindow,
      effectiveTimeWindow,
      visibleSlices,
      sliceColor,
      highlightedSlice,
      toggleHighlightedSlice,
    ],
  );

  return (
    <RadialProfileContext.Provider value={value}>
      {children}
    </RadialProfileContext.Provider>
  );
};

export function useRadialProfile() {
  const context = useContext(RadialProfileContext);
  if (context === undefined) {
    throw new Error(
      "useRadialProfile must be used within a RadialProfileProvider",
    );
  }
  return context;
}
