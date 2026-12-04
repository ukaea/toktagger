from typing import Literal, Union
from pydantic import BaseModel

import base64
import io
import numpy
from PIL import Image

from toktagger.api.schemas import ConfiguredModel


class DataSummary(BaseModel):
    type: str
    description: str
    num_signals: int


class SummaryAxes(BaseModel):
    count: int
    max: float
    min: float


class SummaryValues(SummaryAxes):
    mean: float


class Summary2DValues(SummaryValues):
    shape: tuple[int, int]


class SignalSummary(BaseModel):
    time: SummaryAxes
    values: SummaryValues


class Signal2DSummary(BaseModel):
    time: SummaryAxes
    dim_1: SummaryAxes
    values: Summary2DValues


class ImageDataSummary(DataSummary, SummaryValues):
    type: Literal["video"]
    frame_number: int
    shape: tuple[int, ...]
    height: int
    width: int
    colour_mode: str


class TimeSeriesDataSummary(DataSummary):
    type: Literal["time-series"]
    signal: SignalSummary


class MultiVariateTimeSeriesDataSummary(DataSummary):
    type: Literal["time-series"]
    signals: dict[str, SignalSummary]


class Profile2DDataSummary(DataSummary):
    type: Literal["profile-2d"]
    signal: Signal2DSummary


class MultiVariateProfile2DDataSummary(DataSummary):
    type: Literal["profile-2d"]
    signals: dict[str, Signal2DSummary]


class MultiSignalDataSummary(DataSummary):
    type: Literal["multi-signal"]
    signals: dict[str, SignalSummary | Signal2DSummary]


class RadialProfileDataSummary(DataSummary):
    type: Literal["radial-profile"]
    time: SummaryAxes
    radius: SummaryAxes
    profiles: dict[str, Summary2DValues]
    time_series: dict[str, SignalSummary]


class Data(BaseModel):
    pass


class TimeSeriesData(Data):
    time: list[float]
    values: list[float]

    def summary(self) -> TimeSeriesDataSummary:
        return TimeSeriesDataSummary(
            type="time-series",
            description="Time series signal from one diagnostic inside a Tokamak.",
            num_signals=1,
            signal=SignalSummary(
                time=SummaryAxes(
                    count=len(self.time),
                    max=numpy.nanmax(self.time),
                    min=numpy.nanmin(self.time),
                ),
                values=SummaryValues(
                    count=len(self.values),
                    max=numpy.nanmax(self.values),
                    min=numpy.nanmin(self.values),
                    mean=numpy.nanmean(self.values),
                ),
            ),
        )


class MultiVariateTimeSeriesData(Data):
    values: dict[str, TimeSeriesData | None]

    def summary(self) -> MultiVariateTimeSeriesDataSummary:
        return MultiVariateTimeSeriesDataSummary(
            type="time-series",
            description="Time series signals from one or more diagnostics inside a Tokamak.",
            num_signals=len(self.values),
            signals={
                signal: time_series.summary().signal
                for signal, time_series in self.values.items()
                if time_series
            },
        )


def _summarise_2d_values(values: numpy.ndarray) -> Summary2DValues:
    return Summary2DValues(
        shape=values.shape,
        count=values.size,
        max=numpy.nanmax(values),
        min=numpy.nanmin(values),
        mean=numpy.nanmean(values),
    )


class Profile2DData(Data):
    time: list[float]
    dim_1: list[float]
    values: list[list[float]]

    def summary(self) -> Profile2DDataSummary:
        values = numpy.array(self.values)
        return Profile2DDataSummary(
            type="profile-2d",
            description="2D profile signal from one diagnostic inside a Tokamak (eg, spectrometer). Contains measurements of points along an axis (dim_1) at each time point.",
            num_signals=1,
            signal=Signal2DSummary(
                time=SummaryAxes(
                    count=len(self.time),
                    max=numpy.nanmax(self.time),
                    min=numpy.nanmin(self.time),
                ),
                dim_1=SummaryAxes(
                    count=len(self.dim_1),
                    max=numpy.nanmax(self.dim_1),
                    min=numpy.nanmin(self.dim_1),
                ),
                values=_summarise_2d_values(values),
            ),
        )


class MultiProfile2DData(Data):
    values: dict[str, Profile2DData | None]

    def summary(self) -> MultiVariateProfile2DDataSummary:
        return MultiVariateProfile2DDataSummary(
            type="profile-2d",
            description="2D profile signals from one or more diagnostics inside a Tokamak (eg, spectrometers). Contains measurements of points along an axis (dim_1) at each time point.",
            num_signals=len(self.values),
            signals={
                signal: profile.summary().signal
                for signal, profile in self.values.items()
                if profile
            },
        )


class MultiSignalData(Data):
    values: dict[str, TimeSeriesData | Profile2DData | None]

    def summary(self) -> MultiSignalDataSummary:
        return MultiSignalDataSummary(
            type="multi-signal",
            description="Time series and 2D profile signals from one or more diagnostics inside a Tokamak.",
            num_signals=len(self.values),
            signals={
                signal: data.summary().signal
                for signal, data in self.values.items()
                if data
            },
        )


class RadialProfileData(Data):
    time: list[float]
    radius: list[list[float | None]]  # [time][channel]
    profiles: dict[str, list[list[float | None]]]  # name -> [time][channel]
    time_series: dict[str, TimeSeriesData]

    def summary(self) -> RadialProfileDataSummary:
        radius = numpy.array(self.radius, dtype=float)
        return RadialProfileDataSummary(
            type="radial-profile",
            description="Radial profiles from one or more diagnostics inside a Tokamak (eg, Thomson scattering). Contains measurements at each radius (channel) for each time slice, plus optional time series signals.",
            num_signals=len(self.profiles) + len(self.time_series),
            time=SummaryAxes(
                count=len(self.time),
                max=numpy.nanmax(self.time),
                min=numpy.nanmin(self.time),
            ),
            radius=SummaryAxes(
                count=radius.shape[-1] if radius.size else 0,
                max=numpy.nanmax(radius),
                min=numpy.nanmin(radius),
            ),
            profiles={
                name: _summarise_2d_values(numpy.array(values, dtype=float))
                for name, values in self.profiles.items()
            },
            time_series={
                name: series.summary().signal
                for name, series in self.time_series.items()
            },
        )


class ImageData(Data):
    frame: int
    values: str | list[int]  # Base64-encoded string or raw encoded file bytes

    def summary(self) -> ImageDataSummary:
        # values may be base64-encoded, or raw encoded file bytes when return_raw is set
        encoded = (
            base64.b64decode(self.values)
            if isinstance(self.values, str)
            else bytes(self.values)
        )
        im = Image.open(io.BytesIO(encoded))
        arr = numpy.array(im)
        return ImageDataSummary(
            type="video",
            description="One frame from a camera diagnostic video inside a Tokamak",
            num_signals=1,
            frame_number=self.frame,
            shape=arr.shape,
            height=arr.shape[0],
            width=arr.shape[1],
            colour_mode=im.mode,
            count=arr.size,
            max=arr.max(),
            min=arr.min(),
            mean=arr.mean(),
        )


class DataParams(ConfiguredModel):
    name: Literal["identity"] = "identity"


class ImageParams(DataParams):
    name: Literal["image"] = "image"
    frame: int | None
    # Optional: Return raw encoded image bytes instead of base64.
    return_raw: bool = False


DataResponseType = (
    Data
    | ImageData
    | MultiVariateTimeSeriesData
    | Profile2DData
    | MultiProfile2DData
    | MultiSignalData
    | RadialProfileData
)

DataParamTypes = DataParams | ImageParams

DataSummaryTypes = Union[
    ImageDataSummary,
    TimeSeriesDataSummary,
    MultiVariateTimeSeriesDataSummary,
    Profile2DDataSummary,
    MultiVariateProfile2DDataSummary,
    MultiSignalDataSummary,
    RadialProfileDataSummary,
]
