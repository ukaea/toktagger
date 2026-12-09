import base64
import io
import pathlib
from collections.abc import Iterator

import h5py
import numpy
import pytest
import xarray
from PIL import Image

from tests.defuse_files import write_defuse_file
from toktagger.api.core import data_loaders
from toktagger.api.core.views import Profile2DView
from toktagger.api.schemas.data import (
    DataParams,
    ImageData,
    ImageParams,
    MultiProfile2DData,
    MultiSignalData,
    MultiVariateTimeSeriesData,
    Profile2DData,
    TimeSeriesData,
)
from toktagger.api.schemas.projects import Task
from toktagger.api.schemas.samples import (
    DataTypes,
    DefuseFileData,
    ImageArrayFileData,
    ImageFileData,
    Sample,
    ShotData,
    TimeSeriesFileData,
)
from toktagger.api.schemas.views import Profile2DViewParams


def test_image_file_loader_jpeg():
    img_file = ImageFileData(
        file_name=str(pathlib.Path(__file__).parents[2].joinpath("mast_images")),
        type="jpeg",
        protocol="file",
    )
    sample = Sample(
        shot_id=10000,
        data=img_file,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )
    data_loader = data_loaders.ImageDataLoader()
    image_data = data_loader.get_sample(
        sample, params=ImageParams(name="image", frame=1)
    )
    assert isinstance(image_data, ImageData)
    # Check we got back base64 encoded string
    assert isinstance(image_data.values, str)
    # Convert back to numpy array
    base64_decoded = base64.b64decode(image_data.values)
    image = Image.open(io.BytesIO(base64_decoded))
    assert numpy.array(image).shape == (1079, 881, 3)


def test_image_file_loader_jpeg_raw():
    img_file = ImageFileData(
        file_name=str(pathlib.Path(__file__).parents[2].joinpath("mast_images")),
        type="jpeg",
        protocol="file",
    )
    sample = Sample(
        shot_id=10000,
        data=img_file,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )
    data_loader = data_loaders.ImageDataLoader()
    image_data = data_loader.get_sample(
        sample,
        params=ImageParams(
            name="image",
            frame=1,
            return_raw=True,
        ),
    )
    assert isinstance(image_data, ImageData)
    # Check we got back a list
    assert isinstance(image_data.values, list)

    image = Image.open(io.BytesIO(bytes(image_data.values)))
    assert numpy.array(image).shape == (1079, 881, 3)


def test_image_file_loader_png():
    img_file = ImageFileData(
        file_name=str(pathlib.Path(__file__).parents[2].joinpath("mast_images")),
        type="png",
        protocol="file",
    )
    sample = Sample(
        shot_id=10000,
        data=img_file,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )
    data_loader = data_loaders.ImageDataLoader()
    image_data = data_loader.get_sample(
        sample, params=ImageParams(name="image", frame=1)
    )
    assert isinstance(image_data, ImageData)
    # Check we got back base64 encoded string
    assert isinstance(image_data.values, str)
    # Convert back to numpy array
    base64_decoded = base64.b64decode(image_data.values)
    image = Image.open(io.BytesIO(base64_decoded))
    assert numpy.array(image).shape == (1079, 881, 3)


def test_image_file_loader_png_raw():
    img_file = ImageFileData(
        file_name=str(pathlib.Path(__file__).parents[2].joinpath("mast_images")),
        type="png",
        protocol="file",
    )
    sample = Sample(
        shot_id=10000,
        data=img_file,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )
    data_loader = data_loaders.ImageDataLoader()
    image_data = data_loader.get_sample(
        sample,
        params=ImageParams(
            name="image",
            frame=1,
            return_raw=True,
        ),
    )
    assert isinstance(image_data, ImageData)
    # Check we got back a list
    assert isinstance(image_data.values, list)

    image = Image.open(io.BytesIO(bytes(image_data.values)))
    assert numpy.array(image).shape == (1079, 881, 3)


def test_image_file_loader_missing_frame():
    img_file = ImageFileData(
        file_name=str(pathlib.Path(__file__).parents[2].joinpath("mast_images")),
        type="jpeg",
        protocol="file",
    )
    sample = Sample(
        shot_id=10000,
        data=img_file,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )

    with pytest.raises(data_loaders.FrameNotFoundError):
        data_loaders.ImageDataLoader().get_sample(
            sample, params=ImageParams(name="image", frame=999999)
        )


def test_parquet_file_loader():
    parquet_file = TimeSeriesFileData(
        file_name=str(pathlib.Path(__file__).parents[2].joinpath("10000.parquet")),
        type="parquet",
        protocol="file",
        signal_names=["Ip", "dalpha"],
    )
    sample = Sample(
        shot_id=10000,
        data=parquet_file,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )
    data_loader = data_loaders.TabularDataLoader()
    data = data_loader.get_sample(sample, params=DataParams(name="identity"))
    assert isinstance(data, MultiVariateTimeSeriesData)

    # Check both columns requested are present
    assert data.values.get("Ip")
    assert data.values.get("dalpha")

    # Check values - dalpha should be between 0 and 50
    dalpha_values = numpy.array(data.values.get("dalpha").values)
    ip_values = numpy.array(data.values.get("Ip").values)
    assert numpy.all((dalpha_values >= 0) & (dalpha_values <= 50))

    # Ip should have 4 values of 1000
    assert len(numpy.where(numpy.isclose(ip_values, 1000))[0]) == 4


def test_uda_loader(uda_test):
    uda_shot = ShotData(protocol="uda", signal_names=["ip", "ANE_DENSITY"])
    sample = Sample(
        shot_id=14892,
        data=uda_shot,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )
    data_loader = data_loaders.UDADataLoader()
    data = data_loader.get_sample(sample, params=DataParams(name="identity"))
    assert isinstance(data, MultiVariateTimeSeriesData)

    # Check both columns requested are present
    assert data.values.get("ip")
    assert data.values.get("ANE_DENSITY")

    # Check it contains values and times
    ip_values = numpy.array(data.values.get("ip").values)
    times = numpy.array(data.values.get("ip").time)
    assert numpy.all((ip_values >= -50) & (ip_values <= 1000))
    assert numpy.max(times) < 1.5


def test_uda_camera_loader(uda_test):
    camera_name = "rba"
    uda_shot = ShotData(protocol="uda", signal_names=[camera_name])
    sample = Sample(
        shot_id=30421,
        data=uda_shot,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )
    data_loader = data_loaders.UDACameraDataLoader()
    data = data_loader.get_sample(sample, params=ImageParams(name="image", frame=0))
    assert isinstance(data, ImageData)
    # Check we got back base64 encoded string
    assert isinstance(data.values, str)
    # Convert back to numpy array
    base64_decoded = base64.b64decode(data.values)
    image = Image.open(io.BytesIO(base64_decoded))
    assert numpy.array(image).shape == (912, 768)


def test_uda_camera_loader_frame_metadata_and_missing_frame(uda_test):
    camera_name = "rba"
    uda_shot = ShotData(protocol="uda", signal_names=[camera_name])
    sample = Sample(
        shot_id=30421,
        data=uda_shot,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )

    metadata_signal = xarray.open_dataset(
        f"uda://{camera_name}:{sample.shot_id}",
        engine="uda",
        frame_number=0,
    )
    n_frames = metadata_signal["data"].attrs.get("n_frames")

    assert isinstance(n_frames, (int, numpy.integer))
    assert n_frames > 0

    with pytest.raises(data_loaders.FrameNotFoundError):
        data_loaders.UDACameraDataLoader().get_sample(
            sample,
            params=ImageParams(name="image", frame=int(n_frames)),
        )


def test_uda_loader_radial_profile(uda_test):
    uda_shot = ShotData(protocol="uda", signal_names=["AYC_TE", "AYC_R", "ip"])
    sample = Sample(
        shot_id=30421,
        data=uda_shot,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )
    data = data_loaders.UDADataLoader().get_sample(
        sample, params=DataParams(name="identity")
    )
    assert isinstance(data, MultiSignalData)
    assert isinstance(data.values["AYC_TE"], Profile2DData)
    assert isinstance(data.values["ip"], TimeSeriesData)
    te = numpy.array(data.values["AYC_TE"].values)
    radius = numpy.array(data.values["AYC_R"].values)
    assert te.shape == radius.shape == (len(data.values["AYC_TE"].time), 130)


def _fake_uda_dataset(name: str) -> xarray.Dataset:
    time = numpy.linspace(0, 0.1, 11)
    if name == "TE":
        values = numpy.arange(33, dtype=float).reshape(11, 3)
        return xarray.Dataset(
            {"data": xarray.DataArray(values, dims=["time", "channel"])},
            coords={"time": time, "channel": [1.0, 2.0, 3.0]},
        )
    return xarray.Dataset(
        {"data": xarray.DataArray(numpy.sin(time), dims=["time"])},
        coords={"time": time},
    )


@pytest.mark.parametrize(
    "signal_names,expected_type",
    [
        (["TE", "ip"], MultiSignalData),
        (["TE"], MultiProfile2DData),
        (["ip"], MultiVariateTimeSeriesData),
    ],
)
def test_uda_loader_combines_signal_types(monkeypatch, signal_names, expected_type):
    data_loaders._get_uda_signal.cache_clear()
    monkeypatch.setattr(
        data_loaders.xr,
        "open_dataset",
        lambda path, **kwargs: _fake_uda_dataset(path.split("//")[1].split(":")[0]),
    )
    sample = Sample(
        shot_id=1,
        data=ShotData(protocol="uda", signal_names=signal_names),
        _id="test",
        project_id="test",
        validated_annotations=False,
    )
    data = data_loaders.UDADataLoader().get_sample(
        sample, params=DataParams(name="identity"), min_time_step=0.05
    )
    assert type(data) is expected_type
    for name in signal_names:
        assert len(data.values[name].time) == 2
    data_loaders._get_uda_signal.cache_clear()


def test_uda_loader_keeps_profile_time_slices_without_min_time_step(monkeypatch):
    data_loaders._get_uda_signal.cache_clear()
    monkeypatch.setattr(
        data_loaders.xr,
        "open_dataset",
        lambda path, **kwargs: _fake_uda_dataset(path.split("//")[1].split(":")[0]),
    )
    sample = Sample(
        shot_id=1,
        data=ShotData(protocol="uda", signal_names=["TE", "ip"]),
        _id="test",
        project_id="test",
        validated_annotations=False,
    )
    data = data_loaders.UDADataLoader().get_sample(
        sample, params=DataParams(name="identity"), min_time_step=None
    )
    assert len(data.values["TE"].time) == 11
    data_loaders._get_uda_signal.cache_clear()


def test_uda_camera_loader_bit_depth_scaling(monkeypatch):
    # UDA can return a uint16 array even though the camera's declared bit
    # depth is smaller, e.g. RCO reports depth=8 for shot 54339. Conversion
    # to uint8 should use that declared depth rather than each frame's own
    # min/max, so scaling is consistent across frames.
    camera_name = "rco"
    uda_shot = ShotData(protocol="uda", signal_names=[camera_name])
    sample = Sample(
        shot_id=54339,
        data=uda_shot,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )

    raw_values = numpy.array([[0, 128], [200, 255]], dtype=numpy.uint16)
    fake_dataset = xarray.Dataset(
        {"data": xarray.DataArray(raw_values, dims=["x", "y"], attrs={"depth": 8})}
    )
    monkeypatch.setattr(
        data_loaders.xr, "open_dataset", lambda *args, **kwargs: fake_dataset
    )

    data_loader = data_loaders.UDACameraDataLoader()
    image_data = data_loader.get_sample(
        sample,
        params=ImageParams(name="image", frame=0, return_raw=True),
    )
    assert isinstance(image_data.values, list)
    frame_arr = numpy.array(Image.open(io.BytesIO(bytes(image_data.values))))

    # depth=8 means the declared max value is 255, so scaling is a no-op
    # and every value maps to itself.
    assert numpy.array_equal(frame_arr, raw_values.astype(numpy.uint8))


def test_uda_camera_loader_constant_frame_above_bit_depth_range(monkeypatch):
    # Regression test: a frame with a single constant value above 255 used
    # to be rescaled to all zeros (completely black), since the old code
    # computed range = max - min = 0 for a constant frame. Scaling by the
    # camera's declared bit depth avoids this.
    camera_name = "rco"
    uda_shot = ShotData(protocol="uda", signal_names=[camera_name])
    sample = Sample(
        shot_id=54339,
        data=uda_shot,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )

    raw_values = numpy.full((4, 4), 300, dtype=numpy.uint16)
    fake_dataset = xarray.Dataset(
        {"data": xarray.DataArray(raw_values, dims=["x", "y"], attrs={"depth": 8})}
    )
    monkeypatch.setattr(
        data_loaders.xr, "open_dataset", lambda *args, **kwargs: fake_dataset
    )

    data_loader = data_loaders.UDACameraDataLoader()
    image_data = data_loader.get_sample(
        sample, params=ImageParams(name="image", frame=0)
    )
    base64_decoded = base64.b64decode(image_data.values)
    frame_arr = numpy.array(Image.open(io.BytesIO(base64_decoded)))

    # Value is clipped to the top of the 8-bit range (255), not zeroed out.
    assert numpy.all(frame_arr == 255)


def test_uda_camera_loader_no_bit_depth_falls_back_to_clip(monkeypatch):
    # When the bit depth attribute isn't present, fall back to a plain
    # clip to the uint8 range rather than a per-frame min/max rescale.
    camera_name = "rco"
    uda_shot = ShotData(protocol="uda", signal_names=[camera_name])
    sample = Sample(
        shot_id=54339,
        data=uda_shot,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )

    raw_values = numpy.array([[0, 100], [300, 500]], dtype=numpy.uint16)
    fake_dataset = xarray.Dataset(
        {"data": xarray.DataArray(raw_values, dims=["x", "y"])}
    )
    monkeypatch.setattr(
        data_loaders.xr, "open_dataset", lambda *args, **kwargs: fake_dataset
    )

    data_loader = data_loaders.UDACameraDataLoader()
    image_data = data_loader.get_sample(
        sample, params=ImageParams(name="image", frame=0)
    )
    base64_decoded = base64.b64decode(image_data.values)
    frame_arr = numpy.array(Image.open(io.BytesIO(base64_decoded)))

    assert numpy.array_equal(frame_arr, numpy.array([[0, 100], [255, 255]]))


def test_uda_camera_loader_rco_rgb_uint16(monkeypatch):
    # Regression test for https://github.com/ukaea/toktagger/issues/320: RCO
    # returns a leading time dimension plus three-channel uint16 pixel data,
    # e.g. (1, height, width, 3), with a declared depth of 8. The loader should
    # squeeze the time dimension and convert to a (height, width, 3) uint8 PNG.
    camera_name = "rco"
    uda_shot = ShotData(protocol="uda", signal_names=[camera_name])
    sample = Sample(
        shot_id=54339,
        data=uda_shot,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )

    raw_values = numpy.array(
        [
            [
                [[0, 64, 128], [255, 200, 100]],
                [[10, 20, 30], [40, 50, 60]],
            ]
        ],
        dtype=numpy.uint16,
    )
    fake_dataset = xarray.Dataset(
        {
            "data": xarray.DataArray(
                raw_values,
                dims=["time", "height", "width", "channel"],
                attrs={"depth": 8},
            )
        }
    )
    monkeypatch.setattr(
        data_loaders.xr, "open_dataset", lambda *args, **kwargs: fake_dataset
    )

    data_loader = data_loaders.UDACameraDataLoader()
    image_data = data_loader.get_sample(
        sample, params=ImageParams(name="image", frame=0)
    )
    base64_decoded = base64.b64decode(image_data.values)
    frame_arr = numpy.array(Image.open(io.BytesIO(base64_decoded)))

    # depth=8 means the declared max value is 255, so scaling is a no-op and
    # every channel value maps to itself.
    assert frame_arr.shape == (2, 2, 3)
    assert frame_arr.dtype == numpy.uint8
    assert numpy.array_equal(frame_arr, numpy.squeeze(raw_values).astype(numpy.uint8))


def test_uda_camera_loader_missing_frame(monkeypatch):
    uda_shot = ShotData(protocol="uda", signal_names=["rba"])
    sample = Sample(
        shot_id=30421,
        data=uda_shot,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )

    fake_dataset = xarray.Dataset(
        {
            "data": xarray.DataArray(
                numpy.zeros((2, 2), dtype=numpy.uint8),
                dims=["height", "width"],
                attrs={"n_frames": 450},
            )
        }
    )

    def raise_missing_frame(*args, **kwargs):
        if kwargs["frame_number"] == 450:
            raise RuntimeError("Could not open UDA dataset")
        return fake_dataset

    monkeypatch.setattr(data_loaders.xr, "open_dataset", raise_missing_frame)

    with pytest.raises(data_loaders.FrameNotFoundError):
        data_loaders.UDACameraDataLoader().get_sample(
            sample, params=ImageParams(name="image", frame=450)
        )


def test_uda_camera_loader_non_frame_failure_remains_data_loader_error(monkeypatch):
    uda_shot = ShotData(protocol="uda", signal_names=["rba"])
    sample = Sample(
        shot_id=30421,
        data=uda_shot,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )

    fake_dataset = xarray.Dataset(
        {
            "data": xarray.DataArray(
                numpy.zeros((2, 2), dtype=numpy.uint8),
                dims=["height", "width"],
                attrs={"n_frames": 450},
            )
        }
    )

    def raise_uda_failure(*args, **kwargs):
        if kwargs["frame_number"] == 0:
            return fake_dataset
        raise RuntimeError("UDA server unavailable")

    monkeypatch.setattr(data_loaders.xr, "open_dataset", raise_uda_failure)

    with pytest.raises(data_loaders.DataLoaderError) as exc_info:
        data_loaders.UDACameraDataLoader().get_sample(
            sample, params=ImageParams(name="image", frame=1)
        )
    assert not isinstance(exc_info.value, data_loaders.FrameNotFoundError)


def test_image_array_file_loader_raw():
    arr_file = ImageArrayFileData(
        file_name=str(pathlib.Path(__file__).parents[2].joinpath("single_arr.npy")),
        type="npy",
        protocol="file",
    )
    sample = Sample(
        shot_id=10000,
        data=arr_file,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )

    image_data = data_loaders.ArrayDataLoader().get_sample(
        sample, params=ImageParams(name="image", frame=0, return_raw=True)
    )

    assert isinstance(image_data.values, list)
    image = Image.open(io.BytesIO(bytes(image_data.values)))
    assert numpy.array(image).shape == (10, 10)


def test_image_array_file_loader_upper_out_of_range_frame():
    arr_file = ImageArrayFileData(
        file_name=str(pathlib.Path(__file__).parents[2].joinpath("single_arr.npy")),
        type="npy",
        protocol="file",
    )
    sample = Sample(
        shot_id=10000,
        data=arr_file,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )

    with pytest.raises(data_loaders.FrameNotFoundError):
        data_loaders.ArrayDataLoader().get_sample(
            sample, params=ImageParams(name="image", frame=2)
        )


def test_uda_loader_data_doesnt_exist(uda_test):
    uda_shot = ShotData(protocol="uda", signal_names=["doesnt_exist"])
    sample = Sample(
        shot_id=10000,
        data=uda_shot,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )
    data_loader = data_loaders.UDADataLoader()

    try:
        data_loader.get_sample(sample, params=DataParams(name="identity"))
        pytest.fail("Expected DataLoaderError not raised")
    except data_loaders.DataLoaderError:
        pass


def test_sal_loader():
    try:
        from sal.client import SALClient

        client = SALClient("https://sal.jetdata.eu")
        client.prompt_for_password = False
        client.authenticate()
    except Exception:  # noqa: BLE001 -- any failure means the external server is unreachable
        pytest.skip("Could not contact SAL server")

    sal_shot = ShotData(protocol="sal", signal_names=["ppf/signal/jetppf/magn/ipla"])
    sample = Sample(
        shot_id=87737,
        data=sal_shot,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )
    data_loader = data_loaders.SALDataLoader()
    data = data_loader.get_sample(sample, DataParams(name="identity"))

    ip_values = numpy.array(data.values.get("ppf/signal/jetppf/magn/ipla").values)
    assert numpy.min(ip_values) == -1837277.75
    assert numpy.max(ip_values) == 4664.5283203125


def test_fair_mast_dataloader():
    fair_mast_shot = data_loaders.ShotData(
        protocol="fair_mast",
        signal_names=["magnetics/ip"],
    )

    sample = Sample(
        shot_id=30421,
        data=fair_mast_shot,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )
    data_loader = data_loaders.FAIRMASTDataLoader()
    # FAIR MAST server seems to be a bit flaky at the moment, causing intermittent CI failures
    # Will catch TimeoutError here, and skip the test if encountered
    try:
        data = data_loader.get_sample(sample, params=DataParams(name="identity"))
    except TimeoutError:
        pytest.skip(
            "Timeout error when connecting to FAIR MAST server - skipping test..."
        )
    assert isinstance(data, MultiVariateTimeSeriesData)

    # Check both columns requested are present
    assert data.values.get("magnetics/ip")

    # Check it contains values and times
    ip_values = numpy.array(data.values.get("magnetics/ip").values)
    assert numpy.min(ip_values) == -40806.55078125
    assert numpy.max(ip_values) == 649008.875


@pytest.mark.parametrize("dims", [("time", "psi_norm"), ("psi_norm", "time")])
def test_fair_mast_loader_2d_signal(monkeypatch, dims):
    time = numpy.array([0.0, 0.1, 0.2])
    psi_norm = numpy.array([0.0, 0.25, 0.5, 1.0])
    profile = numpy.arange(12.0).reshape(3, 4)
    stored = profile if dims[0] == "time" else profile.T
    tree = xarray.DataTree.from_dict(
        {
            "equilibrium": xarray.Dataset(
                {"f": (dims, stored)}, coords={"time": time, "psi_norm": psi_norm}
            )
        }
    )
    monkeypatch.setattr(data_loaders.xr, "open_datatree", lambda *_, **__: tree)
    data_loaders._get_fair_mast_signals.cache_clear()
    sample = Sample(
        shot_id=1,
        data=ShotData(protocol="fair_mast", signal_names=["equilibrium/f"]),
        _id="test",
        project_id="test",
        validated_annotations=False,
    )

    data = data_loaders.FAIRMASTDataLoader().get_sample(sample, params=DataParams())

    assert isinstance(data, MultiProfile2DData)
    assert data.values["equilibrium/f"] == Profile2DData(
        time=time.tolist(), dim_1=psi_norm.tolist(), values=profile.tolist()
    )


@pytest.mark.parametrize(
    "file_name",
    [
        "multiple_arrs.npz",
        "single_arr.npz",
        "single_arr.npy",
        "rgb_arr.npz",
        "floats_arr.npy",
    ],
)
@pytest.mark.parametrize("frame", [None, 1])
def test_image_array_file_loader(file_name: str, frame: int | None):
    # Data in numpy arrays has shape (2, 10, 10) for (num_frames, x, y)
    arr_file = ImageArrayFileData(
        file_name=str(pathlib.Path(__file__).parents[2].joinpath(file_name)),
        type=file_name.split(".")[1],
        protocol="file",
        signal_name="y" if file_name == "multiple_arrs.npz" else None,
    )
    sample = Sample(
        shot_id=10000,
        data=arr_file,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )
    data_loader = data_loaders.ArrayDataLoader()
    data = data_loader.get_sample(sample, params=ImageParams(name="image", frame=frame))
    assert isinstance(data, ImageData)

    # Decode base64 back to raw PNG bytes
    png_bytes = base64.b64decode(data.values)

    # Load image from bytes
    im = Image.open(io.BytesIO(png_bytes))

    # Convert to NumPy array
    frame_arr = numpy.array(im)

    # Check it is 10x10
    if file_name == "rgb_arr.npz":
        # With RGB channels
        assert frame_arr.shape == (10, 10, 3)
    else:
        # Greyscale
        assert frame_arr.shape == (10, 10)

    # Check it has correct values
    # If frame not specified, first frame
    # Data is constructed from a range reshaped, so...
    if file_name == "rgb_arr.npz":
        # Check second and third channels are ones
        assert numpy.allclose(frame_arr[..., 1].flatten(), numpy.ones(100))
        assert numpy.allclose(frame_arr[..., 2].flatten(), numpy.ones(100))
        frame_arr = frame_arr[..., 0]
    if frame:
        assert numpy.allclose(frame_arr.flatten(), numpy.arange(100, 200))
    else:
        assert numpy.allclose(frame_arr.flatten(), numpy.arange(0, 100))


@pytest.mark.asyncio
async def test_custom_data_loader(api_client):
    # Check that you cannot create a project with 'test' data loader
    in_project = {
        "name": "test_project",
        "task": Task.VIDEO,
        "query_strategy": "random",
        "data_loader": "test",  # <--- invalid
    }
    response = await api_client.post("/projects", json=in_project)
    assert response.status_code == 422
    assert "Invalid data loader 'test'" in response.json()["detail"][0]["msg"]

    # Create a custom data loader
    @data_loaders.LoaderRegistry.register("test")
    class CustomLoader(data_loaders.DataLoader):
        @classmethod
        def sample_data_type(self) -> type[ShotData]:
            return ShotData

        def get_sample(self, sample: Sample, params: DataParams, **kwargs):
            shot_id = sample.shot_id
            # Return some data, use something from sample to check it is passed in correctly
            return MultiVariateTimeSeriesData(
                values={
                    "test_vals": TimeSeriesData(
                        time=[0, 1], values=[shot_id, shot_id + 1]
                    )
                }
            )

    # Try again to create project with test dataloader, should be valid now
    response = await api_client.post("/projects", json=in_project)
    assert response.status_code == 200
    _project_id = response.json()["_id"]

    # Now create a sample, contents dont matter
    shot_id = 10
    in_sample = [
        {
            "shot_id": shot_id,
            "data": {
                "protocol": "uda",
                "signal_names": ["Ip", "dalpha"],
            },
        },
    ]
    response = await api_client.post(f"/projects/{_project_id}/samples", json=in_sample)
    assert response.status_code == 200
    _sample_id = response.json()[0]

    # And get data from that sample, should use new data loader
    response = await api_client.post(
        f"/projects/{_project_id}/samples/{_sample_id}/data"
    )
    assert response.status_code == 200
    assert response.json()["values"]["test_vals"]["time"] == [0, 1]
    assert response.json()["values"]["test_vals"]["values"] == [shot_id, shot_id + 1]


@pytest.mark.parametrize(
    "name,data_loader,sample_data_model",
    [
        ("image", data_loaders.ImageDataLoader, ImageFileData),
        ("tabular", data_loaders.TabularDataLoader, TimeSeriesFileData),
        ("uda", data_loaders.UDADataLoader, ShotData),
        ("sal", data_loaders.SALDataLoader, ShotData),
        ("fair_mast", data_loaders.FAIRMASTDataLoader, ShotData),
        ("defuse", data_loaders.DefuseDataLoader, DefuseFileData),
    ],
)
def test_loader_registry(name, data_loader, sample_data_model):
    # Check the registry returns the correct class
    assert data_loaders.LoaderRegistry.get(name) == data_loader

    # Check the registry returns the correct sample data schema
    assert (
        data_loaders.LoaderRegistry.get_data_schema(name)
        == sample_data_model.model_json_schema()
    )


def test_uda_loader_keeps_missing_signal_as_none(monkeypatch):
    present = TimeSeriesData(time=[0.0, 1.0], values=[1.0, 2.0])

    def fake_get_uda_signal(name, *args, **kwargs):
        if name == "missing":
            raise RuntimeError("signal not found")
        return present

    monkeypatch.setattr(data_loaders, "_get_uda_signal", fake_get_uda_signal)
    sample = Sample(
        shot_id=1,
        data=ShotData(protocol="uda", signal_names=["ip", "missing"]),
        _id="test",
        project_id="test",
        validated_annotations=False,
    )

    data = data_loaders.UDADataLoader().get_sample(sample, params=DataParams())

    assert isinstance(data, MultiVariateTimeSeriesData)
    assert data.values == {"ip": present, "missing": None}


def test_profile_view_returns_empty_profile_for_missing_signal():
    view = Profile2DView(Profile2DViewParams(signal_name="missing"))
    data = MultiVariateTimeSeriesData(values={"missing": None})

    assert view(data) == Profile2DData(time=[], dim_1=[], values=[])


def test_profile_view_missing_signal_in_multi_profile_data():
    profile = Profile2DData(time=[0.0, 1.0], dim_1=[0.0, 1.0], values=[[1.0, 2.0]] * 2)
    data = MultiProfile2DData(values={"a": profile, "missing": None})

    view = Profile2DView(Profile2DViewParams(signal_name="missing"))
    assert view(data) == Profile2DData(time=[], dim_1=[], values=[])

    loaded = Profile2DView(Profile2DViewParams(signal_name="a"))(data)
    assert loaded.time == [0.0, 1.0]


def test_combine_signals_time_series_with_missing():
    ts = TimeSeriesData(time=[0.0], values=[1.0])
    result = data_loaders._combine_signals({"a": ts, "b": None}, "none")
    assert isinstance(result, MultiVariateTimeSeriesData)
    assert result.values == {"a": ts, "b": None}


def test_combine_signals_profiles_with_missing():
    profile = Profile2DData(time=[0.0], dim_1=[0.0], values=[[1.0]])
    result = data_loaders._combine_signals({"a": profile, "b": None}, "none")
    assert isinstance(result, MultiProfile2DData)
    assert result.values == {"a": profile, "b": None}


def test_combine_signals_all_missing_raises():
    with pytest.raises(data_loaders.DataLoaderError, match="none"):
        data_loaders._combine_signals({"a": None, "b": None}, "none")


def test_combine_signals_mixed_types():
    ts = TimeSeriesData(time=[0.0], values=[1.0])
    profile = Profile2DData(time=[0.0], dim_1=[0.0], values=[[1.0]])
    result = data_loaders._combine_signals({"a": ts, "b": profile, "c": None}, "none")
    assert isinstance(result, MultiSignalData)
    assert result.values == {"a": ts, "b": profile, "c": None}


def test_uda_loader_all_signals_missing_raises(monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("signal not found")

    monkeypatch.setattr(data_loaders, "_get_uda_signal", fail)
    sample = Sample(
        shot_id=1,
        data=ShotData(protocol="uda", signal_names=["a", "b"]),
        _id="test",
        project_id="test",
        validated_annotations=False,
    )

    with pytest.raises(data_loaders.DataLoaderError):
        data_loaders.UDADataLoader().get_sample(sample, params=DataParams())


@pytest.fixture
def defuse_file(tmp_path: pathlib.Path) -> Iterator[pathlib.Path]:
    data_loaders._get_defuse_signals.cache_clear()
    yield write_defuse_file(tmp_path / "MASTUno12345.h5")
    data_loaders._get_defuse_signals.cache_clear()


def _defuse_sample(file_path: pathlib.Path, signal_names: list[str] | None) -> Sample:
    return Sample(
        shot_id=12345,
        data=DefuseFileData(
            file_name=str(file_path), type="h5", signal_names=signal_names
        ),
        _id="test",
        project_id="test",
        validated_annotations=False,
    )


def test_defuse_loader_resolves_signal_versions(defuse_file):
    data = data_loaders.DefuseDataLoader().get_sample(
        _defuse_sample(
            defuse_file, ["IPLA", "ZMAG", "ZMAG_v1", "missing", "Termination_v1"]
        ),
        params=DataParams(name="identity"),
    )
    assert isinstance(data, MultiVariateTimeSeriesData)
    assert data.values["IPLA"].values[0] == pytest.approx(0.0)
    assert data.values["ZMAG"].values[0] == pytest.approx(2.0)
    assert data.values["ZMAG_v1"].values[0] == pytest.approx(1.0)
    assert data.values["missing"] is None
    assert data.values["Termination_v1"] is None


def test_defuse_loader_loads_latest_of_all_signals(defuse_file):
    data = data_loaders.DefuseDataLoader().get_sample(
        _defuse_sample(defuse_file, None), params=DataParams(name="identity")
    )
    assert sorted(data.values) == ["IPLA", "ZMAG"]
    assert data.values["ZMAG"].values[0] == pytest.approx(2.0)


def test_defuse_loader_time_window_and_downsampling(defuse_file):
    data = data_loaders.DefuseDataLoader().get_sample(
        _defuse_sample(defuse_file, ["IPLA"]),
        params=DataParams(name="identity"),
        time_min=0.2,
        time_max=0.8,
        min_time_step=0.1,
    )
    signal = data.values["IPLA"]
    assert signal.time[0] >= 0.2 - 1e-6
    assert signal.time[-1] <= 0.8 + 1e-6
    assert numpy.diff(signal.time) == pytest.approx(0.1)
    assert signal.values == pytest.approx(signal.time, abs=1e-6)


def test_defuse_loader_raises_when_no_signals_load(defuse_file):
    with pytest.raises(data_loaders.DataLoaderError):
        data_loaders.DefuseDataLoader().get_sample(
            _defuse_sample(defuse_file, ["missing"]),
            params=DataParams(name="identity"),
        )


def test_defuse_loader_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        data_loaders.DefuseDataLoader().get_sample(
            _defuse_sample(tmp_path / "MASTUno1.h5", ["IPLA"]),
            params=DataParams(name="identity"),
        )


def test_defuse_loader_ignores_detection_results(defuse_file):
    data = data_loaders.DefuseDataLoader().get_sample(
        _defuse_sample(defuse_file, None), params=DataParams(name="identity")
    )
    assert "IPLA" in data.values
    assert all(not name.startswith("objDIS") for name in data.values)


def test_defuse_loader_drops_non_finite_samples(tmp_path):
    data_loaders._get_defuse_signals.cache_clear()
    file_path = tmp_path / "MASTUno1.h5"
    with h5py.File(file_path, "w") as h5_file:
        group = h5_file.create_group("SIG/IPLA_v1")
        group["time"] = numpy.array([0.0, 1.0, 2.0, numpy.nan])
        group["signal"] = numpy.array([1.0, numpy.inf, 3.0, 4.0])

    data = data_loaders.DefuseDataLoader().get_sample(
        _defuse_sample(file_path, ["IPLA"]), params=DataParams(name="identity")
    )
    assert data.values["IPLA"].time == [0.0, 2.0]
    assert data.values["IPLA"].values == [1.0, 3.0]


def test_defuse_loader_requires_sig_group(tmp_path):
    data_loaders._get_defuse_signals.cache_clear()
    file_path = tmp_path / "MASTUno1.h5"
    with h5py.File(file_path, "w") as h5_file:
        h5_file.create_group("objDIS")

    with pytest.raises(data_loaders.DataLoaderError, match="SIG"):
        data_loaders.DefuseDataLoader().get_sample(
            _defuse_sample(file_path, ["IPLA"]), params=DataParams(name="identity")
        )


def test_defuse_loader_rejects_s3_files(defuse_file):
    sample = _defuse_sample(defuse_file, ["IPLA"])
    sample.data = DefuseFileData(
        file_name=str(defuse_file), type="h5", protocol="s3", signal_names=["IPLA"]
    )
    with pytest.raises(data_loaders.DataLoaderError, match="local files"):
        data_loaders.DefuseDataLoader().get_sample(
            sample, params=DataParams(name="identity")
        )


def test_defuse_loader_rejects_image_params(defuse_file):
    with pytest.raises(TypeError):
        data_loaders.DefuseDataLoader().get_sample(
            _defuse_sample(defuse_file, ["IPLA"]),
            params=ImageParams(name="image", frame=0),
        )


def test_defuse_loader_rejects_other_sample_data(defuse_file):
    sample = _defuse_sample(defuse_file, ["IPLA"])
    sample.data = ShotData(protocol="uda", signal_names=["IPLA"])
    with pytest.raises(TypeError):
        data_loaders.DefuseDataLoader().get_sample(
            sample, params=DataParams(name="identity")
        )


def test_defuse_loader_caches_per_signal_selection(defuse_file):
    loader = data_loaders.DefuseDataLoader()
    params = DataParams(name="identity")
    loader.get_sample(_defuse_sample(defuse_file, ["IPLA"]), params=params)
    data = loader.get_sample(_defuse_sample(defuse_file, ["ZMAG"]), params=params)
    assert list(data.values) == ["ZMAG"]
    assert data_loaders._get_defuse_signals.cache_info().currsize == 2


@pytest.mark.parametrize(
    "payload,expected_type",
    [
        (
            {"file_name": "MASTUno1.h5", "type": "h5", "protocol": "file"},
            DefuseFileData,
        ),
        (
            {"file_name": "1.parquet", "type": "parquet", "protocol": "file"},
            TimeSeriesFileData,
        ),
    ],
)
def test_sample_data_union_selects_defuse_by_type(payload, expected_type):
    sample = Sample(
        shot_id=1,
        data=payload,
        _id="test",
        project_id="test",
        validated_annotations=False,
    )
    assert type(sample.data) is expected_type
    assert expected_type in DataTypes.__args__
