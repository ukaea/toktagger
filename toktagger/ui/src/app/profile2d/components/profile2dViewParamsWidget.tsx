"use client";
import { useSample } from "@/app/contexts/SampleContext";
import { getSignalNames, shallowEqual } from "@/app/utils";
import {
  MAX_STFT_NFFT,
  MAX_STFT_NPERSEG,
  Profile2DViewParams,
  STFTParams,
  STFTParamsSchema,
  STFTWindowSchema,
} from "@/types";
import {
  ComboBox,
  Flex,
  Item,
  NumberField,
  Picker,
  Switch,
} from "@adobe/react-spectrum";
import { useEffect, useState } from "react";

const DEFAULT_STFT_PARAMS: STFTParams = STFTParamsSchema.parse({});

// A stable reference, because NumberField resets the typed text when formatOptions changes identity.
const FREQUENCY_FORMAT_OPTIONS: Intl.NumberFormatOptions = {
  maximumFractionDigits: 6,
};

export function Profile2DViewParamsWidget() {
  const { sample, data, viewParams, setViewParams } = useSample();
  // Seed from any already-restored value in context instead of starting blank.
  const initialParams =
    viewParams.name === "profile_2d"
      ? (viewParams as Profile2DViewParams)
      : null;
  const [selectedSignal, setSelectedSignal] = useState<string | null>(
    initialParams?.signal_name ?? null,
  );
  const [logScale, setLogScale] = useState<boolean>(
    initialParams?.log_scale ?? false,
  );
  const [stft, setStft] = useState<STFTParams>(
    initialParams?.stft ?? DEFAULT_STFT_PARAMS,
  );
  const [frequencyMin, setFrequencyMin] = useState<number | undefined>(
    initialParams?.dim_1_min,
  );
  const [frequencyMax, setFrequencyMax] = useState<number | undefined>(
    initialParams?.dim_1_max,
  );

  const signalNames = getSignalNames(sample);
  const firstSignal = signalNames[0];
  const isSpectrogram =
    data !== null && "kind" in data && data.kind === "spectrogram";

  useEffect(() => {
    if (firstSignal && !selectedSignal) {
      setSelectedSignal(firstSignal);
    }
  }, [firstSignal, selectedSignal]);

  useEffect(() => {
    if (!selectedSignal) return;

    setViewParams((prevParams) => {
      const nextParams: Profile2DViewParams = {
        ...(prevParams as Profile2DViewParams),
        name: "profile_2d",
        signal_name: selectedSignal,
        log_scale: logScale,
        stft: stft,
        dim_1_min: frequencyMin,
        dim_1_max: frequencyMax,
      };

      // Only update if the params actually changed
      return shallowEqual(prevParams, nextParams) ? prevParams : nextParams;
    });
  }, [
    selectedSignal,
    logScale,
    stft,
    frequencyMin,
    frequencyMax,
    setViewParams,
  ]);

  const onWindowSizeChange = (nperseg: number) => {
    if (isNaN(nperseg) || nperseg < 2 || nperseg > MAX_STFT_NPERSEG) return;
    // Keep overlap and FFT length valid against the new window size.
    setStft((prev) => ({
      ...prev,
      nperseg,
      noverlap: Math.min(prev.noverlap, nperseg - 1),
      nfft: prev.nfft != null && prev.nfft < nperseg ? nperseg : prev.nfft,
    }));
  };

  const onOverlapChange = (noverlap: number) => {
    if (isNaN(noverlap)) return;
    setStft((prev) => ({
      ...prev,
      noverlap: Math.min(Math.max(noverlap, 0), prev.nperseg - 1),
    }));
  };

  const onFftLengthChange = (nfft: number) => {
    setStft((prev) => ({
      ...prev,
      nfft: isNaN(nfft)
        ? null
        : Math.min(Math.max(nfft, prev.nperseg), MAX_STFT_NFFT),
    }));
  };

  const onFrequencyMinChange = (value: number) => {
    if (isNaN(value)) return setFrequencyMin(undefined);
    if (frequencyMax !== undefined && value >= frequencyMax) return;
    setFrequencyMin(value);
  };

  const onFrequencyMaxChange = (value: number) => {
    if (isNaN(value)) return setFrequencyMax(undefined);
    if (frequencyMin !== undefined && value <= frequencyMin) return;
    setFrequencyMax(value);
  };

  const onWindowChange = (key: unknown) => {
    const result = STFTWindowSchema.safeParse(key);
    if (!result.success) return;
    setStft((prev) => ({ ...prev, window: result.data }));
  };

  return (
    <Flex direction="column" alignItems="start" gap="size-200" width="100%">
      <ComboBox
        label="Select Signal"
        width="100%"
        selectedKey={selectedSignal}
        onSelectionChange={(key) => setSelectedSignal(key as string)}
      >
        {signalNames.map((signal) => (
          <Item key={signal}>{signal}</Item>
        ))}
      </ComboBox>
      <Switch isSelected={logScale} onChange={setLogScale}>
        Log Scale
      </Switch>
      {isSpectrogram && (
        <>
          <NumberField
            label="Window size"
            width="100%"
            description="Number of samples in each FFT segment. A larger window gives finer frequency resolution but coarser time resolution."
            value={stft.nperseg}
            minValue={2}
            maxValue={MAX_STFT_NPERSEG}
            step={1}
            onChange={onWindowSizeChange}
          />
          <NumberField
            label="Overlap"
            width="100%"
            description="Number of samples that adjacent segments share. More overlap gives a smoother time axis but takes longer to compute."
            value={stft.noverlap}
            minValue={0}
            maxValue={stft.nperseg - 1}
            step={1}
            onChange={onOverlapChange}
          />
          <Picker
            label="Window"
            width="100%"
            description="Taper applied to each segment to reduce spectral leakage."
            selectedKey={stft.window}
            onSelectionChange={onWindowChange}
          >
            {STFTWindowSchema.options.map((window) => (
              <Item key={window}>{window}</Item>
            ))}
          </Picker>
          <NumberField
            label="FFT length"
            width="100%"
            description="Length of each FFT. A value larger than the window size pads the segment with zeros to interpolate the frequency axis. Leave empty to use the window size."
            value={stft.nfft ?? NaN}
            minValue={stft.nperseg}
            maxValue={MAX_STFT_NFFT}
            step={1}
            onChange={onFftLengthChange}
          />
          <NumberField
            label="Min frequency (kHz)"
            width="100%"
            description="Lowest frequency to show. Leave empty for no lower limit."
            value={frequencyMin ?? NaN}
            minValue={0}
            maxValue={frequencyMax}
            formatOptions={FREQUENCY_FORMAT_OPTIONS}
            onChange={onFrequencyMinChange}
          />
          <NumberField
            label="Max frequency (kHz)"
            width="100%"
            description="Highest frequency to show. Leave empty for no upper limit."
            value={frequencyMax ?? NaN}
            minValue={frequencyMin ?? 0}
            formatOptions={FREQUENCY_FORMAT_OPTIONS}
            onChange={onFrequencyMaxChange}
          />
        </>
      )}
    </Flex>
  );
}
