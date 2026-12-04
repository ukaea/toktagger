import json

import numpy
import pytest

from toktagger.api.core.views import RadialProfileView
from toktagger.api.schemas.data import (
    MultiSignalData,
    Profile2DData,
    MultiVariateTimeSeriesData,
    TimeSeriesData,
)
from toktagger.api.schemas.views import RadialProfileViewParams
from tests.radial_definitions import (
    RADIAL_CHANNELS,
    RADIAL_GAP_CHANNEL,
    RADIAL_TIME,
    synthetic_ne,
    synthetic_signals,
)


def signal_data(*names: str) -> MultiSignalData:
    signals = synthetic_signals()
    return MultiSignalData(values={name: signals[name] for name in names})


def test_radial_profile_view_shows_all_profiles_in_order():
    result = RadialProfileView(RadialProfileViewParams())(signal_data("TE", "NE", "ip"))

    assert list(result.profiles) == ["TE", "NE"]
    assert result.time == RADIAL_TIME.tolist()
    # Without a radius signal, dim_1 is broadcast to every slice
    assert all(row == RADIAL_CHANNELS.tolist() for row in result.radius)
    assert list(result.time_series) == ["ip"]


def test_radial_profile_view_serialises_nan_as_null():
    result = RadialProfileView(RadialProfileViewParams())(signal_data("TE", "NE"))
    serialised = json.loads(result.model_dump_json())

    assert numpy.allclose(
        numpy.array(serialised["profiles"]["NE"], dtype=float), synthetic_ne()
    )
    assert all(row[RADIAL_GAP_CHANNEL] is None for row in serialised["profiles"]["TE"])
    assert len(serialised["profiles"]["TE"]) == len(RADIAL_TIME)


def test_radial_profile_view_rejects_mismatched_grids():
    with pytest.raises(RuntimeError, match="same time and radius grid"):
        RadialProfileView(RadialProfileViewParams())(signal_data("TE", "NE_COARSE"))


def test_radial_profile_view_rejects_mismatched_radii():
    data = signal_data("TE", "NE")
    ne = data.values["NE"]
    assert isinstance(ne, Profile2DData)
    data.values["NE"] = ne.model_copy(update={"dim_1": [r + 0.01 for r in ne.dim_1]})

    with pytest.raises(RuntimeError, match="same time and radius grid"):
        RadialProfileView(RadialProfileViewParams())(data)


def test_radial_profile_view_requires_profile():
    data = MultiVariateTimeSeriesData(
        values={"ip": TimeSeriesData(time=[0, 1], values=[0, 1])}
    )
    with pytest.raises(RuntimeError, match="No 2D profile"):
        RadialProfileView(RadialProfileViewParams())(data)
