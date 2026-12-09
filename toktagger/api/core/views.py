import numpy as np
import xarray as xr

from toktagger.api.core.annotators import compute_stft
from toktagger.api.schemas.data import (
    Data,
    MultiProfile2DData,
    MultiSignalData,
    MultiVariateTimeSeriesData,
    Profile2DData,
    RadialProfileData,
    TimeSeriesData,
)
from toktagger.api.schemas.views import (
    Profile2DViewParams,
    RadialProfileViewParams,
    ViewParams,
    ViewType,
)


class IdentityView:
    def __init__(self, params: ViewParams):
        self.params = params

    def __call__(self, data: Data):
        return data


class Profile2DView:
    def __init__(self, params: Profile2DViewParams):
        self.params = params

    def convert_profile_to_view(
        self, data: Profile2DData | TimeSeriesData
    ) -> Profile2DData:
        if isinstance(data, TimeSeriesData):
            dim_1, time, values = compute_stft(data)  # shape (dim_1, time)
        elif isinstance(data, Profile2DData):
            time = np.array(data.time)
            dim_1 = np.array(data.dim_1)
            values = np.array(data.values).T  # (time, dim_1) -> (dim_1, time)
        else:
            raise TypeError(f"Unsupported data type for Profile2DView: {type(data)}")

        # Clip to time/frequency range
        time_min = (
            self.params.time_min if self.params.time_min is not None else time.min()
        )
        time_max = (
            self.params.time_max if self.params.time_max is not None else time.max()
        )

        if (
            self.params.time_min is not None
            and self.params.time_max is not None
            and self.params.time_min == self.params.time_max
        ):
            raise RuntimeError("time_min and time_max must not be equal")

        dim_1_min = (
            self.params.dim_1_min if self.params.dim_1_min is not None else dim_1.min()
        )
        dim_1_max = (
            self.params.dim_1_max if self.params.dim_1_max is not None else dim_1.max()
        )

        values_min = (
            self.params.values_min
            if self.params.values_min is not None
            else np.nanmin(values)
        )
        values_max = (
            self.params.values_max
            if self.params.values_max is not None
            else np.nanmax(values)
        )

        ds = xr.DataArray(
            values, coords={"dim_1": dim_1, "time": time}, dims=["dim_1", "time"]
        )
        ds = ds.sel(time=slice(time_min, time_max))
        ds = ds.sel(dim_1=slice(dim_1_min, dim_1_max))
        ds = ds.clip(values_min, values_max)

        return Profile2DData(
            time=ds.time.values.tolist(),
            dim_1=ds.dim_1.values.tolist(),
            values=ds.values.tolist(),
        )

    def __call__(
        self, data: MultiProfile2DData | MultiVariateTimeSeriesData
    ) -> Profile2DData:
        if self.params.signal_name not in data.values:
            raise RuntimeError("Signal name not found in data")

        profile_data = data.values.get(self.params.signal_name, None)

        if profile_data is None:
            return Profile2DData(time=[], dim_1=[], values=[])

        return self.convert_profile_to_view(profile_data)


class RadialProfileView:
    def __init__(self, params: RadialProfileViewParams):
        self.params = params

    def __call__(
        self, data: MultiSignalData | MultiProfile2DData | MultiVariateTimeSeriesData
    ) -> RadialProfileData:
        profiles = {
            name: value
            for name, value in data.values.items()
            if isinstance(value, Profile2DData)
        }
        if not profiles:
            raise RuntimeError("No 2D profile signal found for radial profile view")

        first_name, first_profile = next(iter(profiles.items()))
        first_shape = np.shape(first_profile.values)
        if not all(
            np.shape(profile.values) == first_shape
            and np.array_equal(profile.time, first_profile.time)
            and np.array_equal(profile.dim_1, first_profile.dim_1)
            for profile in profiles.values()
        ):
            raise RuntimeError(
                f"All 2D profiles must have the same time and radius grid as {first_name}"
            )

        radius = np.broadcast_to(
            np.array(first_profile.dim_1, dtype=float), first_shape
        )

        time_series = {
            name: value
            for name, value in data.values.items()
            if isinstance(value, TimeSeriesData)
        }

        return RadialProfileData(
            time=first_profile.time,
            radius=radius.tolist(),
            profiles={name: profile.values for name, profile in profiles.items()},
            time_series=time_series,
        )


DATA_VIEWS = {
    ViewType.IDENTITY: IdentityView,
    ViewType.PROFILE_2D: Profile2DView,
    ViewType.RADIAL_PROFILE: RadialProfileView,
}
