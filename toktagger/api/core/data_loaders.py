import base64
import inspect
import io
import os
import pathlib
import re
from abc import ABC, abstractmethod
from functools import lru_cache
from pathlib import Path
from typing import ClassVar

import h5py
import numpy as np
import pandas as pd
import pydantic
import pyuda
import xarray as xr
from PIL import Image
from sal.client import SALClient

from toktagger.api import config
from toktagger.api.schemas.data import (
    DataParams,
    DataParamTypes,
    DataResponseType,
    ImageData,
    ImageParams,
    MultiProfile2DData,
    MultiVariateTimeSeriesData,
    Profile2DData,
    TimeSeriesData,
)
from toktagger.api.schemas.samples import (
    DataTypes,
    DefuseFileData,
    FileData,
    ImageArrayFileData,
    ImageFileData,
    Sample,
    ShotData,
    TimeSeriesFileData,
)

# Set UDA env var defaults so the pyuda client works correctly outside of Freia.
os.environ["UDA_HOST"] = os.environ.get("UDA_HOST", config.settings.uda.host)
os.environ["UDA_META_PLUGINNAME"] = os.environ.get(
    "UDA_META_PLUGINNAME", config.settings.uda.meta_pluginname
)
os.environ["UDA_METANEW_PLUGINNAME"] = os.environ.get(
    "UDA_METANEW_PLUGINNAME", config.settings.uda.metanew_pluginname
)

# Set SAL env var defaults so the SAL client works correctly.
os.environ["SAL_HOST"] = os.environ.get("SAL_HOST", config.settings.sal.host)


class DataLoaderError(Exception):
    """Custom exception for data loader errors."""


class FrameNotFoundError(DataLoaderError):
    """The requested video frame does not exist."""


class DataLoader(ABC):
    signal_name_help: ClassVar[str | None] = None
    min_signal_names: ClassVar[int] = 0
    max_signal_names: ClassVar[int | None] = None
    supports_latest_shot: ClassVar[bool] = False

    @classmethod
    def latest_shot(cls) -> int:
        """Return the highest shot number available from the data source."""
        raise NotImplementedError(
            f"Data loader '{cls.__name__}' cannot find the latest shot."
        )

    @classmethod
    @abstractmethod
    def sample_data_type(
        cls,
    ) -> type[DataTypes]:
        # Return whatever type the data loader expects to be passed in as sample_data when getting the sample
        pass

    @abstractmethod
    def get_sample(
        self,
        sample: Sample,
        params: DataParamTypes = DataParams(),
        **kwargs,
    ) -> DataResponseType:
        pass


class LoaderRegistry:
    _registry: ClassVar[dict[str, DataLoader]] = {}

    @classmethod
    def register(cls, name: str):
        def decorator(loader_class: DataLoader):
            if not issubclass(loader_class, DataLoader):
                raise TypeError(
                    f"Loader '{name}' does not inherit from DataLoader base class."
                )
            if (sample_data_type := loader_class.sample_data_type()) not in (
                ShotData,
                FileData,
                ImageFileData,
                ImageArrayFileData,
                TimeSeriesFileData,
                DefuseFileData,
            ):
                raise ValueError(
                    f"Loader '{name}' must expect a supported data type as an input, but got '{sample_data_type}'."
                )
            cls._registry[name] = loader_class
            return loader_class

        return decorator

    @classmethod
    def get(cls, name: str):
        loader_class: DataLoader | None = cls._registry.get(name)
        if not loader_class:
            raise ValueError(f"No DataLoader class called '{name}' found in registry!")
        return loader_class

    @classmethod
    def names(cls):
        return list(cls._registry.keys())

    @classmethod
    def get_data_schema(cls, name: str):
        loader_class: DataLoader | None = cls._registry.get(name)
        if not loader_class:
            raise ValueError(f"No DataLoader class called '{name}' found in registry!")
        return loader_class.sample_data_type().model_json_schema()

    @classmethod
    def get_signal_name_help(cls, name: str) -> str | None:
        return cls.get(name).signal_name_help

    @classmethod
    def supports_latest_shot(cls, name: str) -> bool:
        return cls.get(name).supports_latest_shot

    @classmethod
    def check_signal_names(cls, name: str, signal_names: list[str]) -> None:
        """Raise a ValueError if the number of signal names is not valid for this loader."""
        loader_class = cls.get(name)
        minimum, maximum = loader_class.min_signal_names, loader_class.max_signal_names
        if maximum == 0 and signal_names:
            raise ValueError(f"Data loader '{name}' does not use signal names.")
        if len(signal_names) < minimum:
            raise ValueError(
                f"Data loader '{name}' needs at least {minimum} signal name(s)."
            )
        if maximum is not None and len(signal_names) > maximum:
            raise ValueError(
                f"Data loader '{name}' accepts at most {maximum} signal name(s)."
            )

    @classmethod
    def signal_name_fields(
        cls, name: str, signal_names: list[str]
    ) -> dict[str, list[str] | str | None]:
        """Return the sample data fields which hold the given signal names for this loader."""
        data_fields = cls.get(name).sample_data_type().model_fields
        if "signal_names" in data_fields:
            # An empty list means "load all columns" for loaders whose field defaults to None.
            if not signal_names and data_fields["signal_names"].default is None:
                return {"signal_names": None}
            return {"signal_names": signal_names}
        if "signal_name" in data_fields:
            return {"signal_name": signal_names[0] if signal_names else None}
        return {}


@LoaderRegistry.register("image")
class ImageDataLoader(DataLoader):
    """DataLoader for retrieving data using a folder of image files"""

    max_signal_names = 0

    @classmethod
    def sample_data_type(cls) -> type[ImageFileData]:
        return ImageFileData

    @pydantic.validate_call
    def get_sample(self, sample: Sample, params: ImageParams, **kwargs) -> ImageData:
        if not isinstance(sample.data, ImageFileData):
            raise TypeError(
                f"Expected sample data of type 'ImageFileData' but got '{type(sample.data)}'"
            )

        sample_data: ImageFileData = sample.data

        # Find directory of images
        dir_path = pathlib.Path(sample_data.file_name).resolve()
        if not dir_path.exists() or not dir_path.is_dir():
            raise FileNotFoundError(
                f"Could not find directory at '{dir_path}', relative to {pathlib.Path().cwd()} - {list(pathlib.Path().cwd().iterdir())}"
            )
        # Open image which represents frame selected
        if params.name != "image":
            raise ValueError("Must provide image data parameters!")
        elif params.frame is None:
            files = sorted(dir_path.iterdir())
            if len(files) == 0:
                raise FrameNotFoundError("No files exist in specified directory!")
            file_path = files[0]
        else:
            file_path = dir_path.joinpath(f"{params.frame}.{sample_data.type}")
        if not file_path.exists():
            raise FrameNotFoundError(
                f"Could not find image file at '{file_path}', relative to {pathlib.Path().cwd()}"
            )
        # return raw encoded file bytes if return_raw is True
        if params.return_raw:
            return ImageData(
                frame=file_path.name.split(".")[0],
                values=list(file_path.read_bytes()),
            )

        im = Image.open(file_path)

        buffer = io.BytesIO()
        im.save(buffer, format="PNG")
        buffer.seek(0)

        return ImageData(
            frame=file_path.name.split(".")[0],
            values=base64.b64encode(buffer.getvalue()).decode(),
        )


@LoaderRegistry.register("image-array")
class ArrayDataLoader(DataLoader):
    """DataLoader for retrieving data using Numpy array files."""

    signal_name_help = (
        "Use the name of one array in the .npz file. Leave this field empty if the "
        "file contains only one array."
    )
    max_signal_names = 1

    @classmethod
    def sample_data_type(cls) -> type[ImageArrayFileData]:
        return ImageArrayFileData

    @pydantic.validate_call
    def get_sample(self, sample: Sample, params: ImageParams, **kwargs) -> ImageData:
        if not isinstance(sample.data, ImageArrayFileData):
            raise TypeError(
                f"Expected sample data of type 'ImageArrayFileData' but got '{type(sample.data)}'"
            )

        sample_data: ImageArrayFileData = sample.data

        # Find file
        file_path = pathlib.Path(sample_data.file_name).resolve()
        if not file_path.exists():
            raise FileNotFoundError(
                f"Could not find directory at '{file_path}', relative to {pathlib.Path().cwd()} - {list(pathlib.Path().cwd().iterdir())}"
            )
        # Load array
        if sample_data.type == "npz":
            with np.load(file_path, allow_pickle=False) as img_data:
                arr_names = img_data.files
                if sample_data.signal_name is not None:
                    if sample_data.signal_name in arr_names:
                        arr: np.ndarray = img_data[sample_data.signal_name]
                    else:
                        raise DataLoaderError(
                            f"Signal name {sample_data.signal_name} not found in array file! Available keys are: {arr_names}"
                        )
                else:
                    if len(arr_names) == 1:
                        arr: np.ndarray = img_data[arr_names[0]]
                    else:
                        raise DataLoaderError(
                            f"Signal name not provided, but multiple options found in array file! Available keys are: {arr_names}"
                        )
        else:
            arr: np.ndarray = np.load(file_path, allow_pickle=False)

        # Check array is 3D, frame x height x width, or 4D, frame x height x width x rgb
        if len(arr.shape) != 3 and not (len(arr.shape) == 4 and arr.shape[-1] == 3):
            raise DataLoaderError(
                f"""Expected array to have three dimensions representing (frame, height, width),
                or 4 dimensions representing (frame, height, width, RGB),
                but found {len(arr.shape)} dimensions!"""
            )

        # If any values > 255, scale arr to be 1-255
        if np.any(arr > 255):
            val_range = arr.max() - arr.min()
            arr = arr - arr.min()
            # Avoid divide by zero in case where image is uniform
            if val_range:
                arr = arr / val_range
            arr *= 255
        arr = arr.astype(np.uint8)

        if params.name != "image":
            raise DataLoaderError("Must provide image data parameters!")

        frame = params.frame if params.frame is not None else 0

        if frame < 0 or frame >= arr.shape[0]:
            raise FrameNotFoundError(
                f"Frame {frame} unavailable! Available frame range is 0 to {arr.shape[0] - 1}."
            )

        frame_arr = arr[frame, ...]

        im = Image.fromarray(frame_arr)
        buffer = io.BytesIO()
        im.save(buffer, format="PNG")
        buffer.seek(0)
        png_bytes = buffer.getvalue()

        return ImageData(
            frame=frame,
            values=(
                list(png_bytes)
                if params.return_raw
                else base64.b64encode(png_bytes).decode()
            ),
        )


@LoaderRegistry.register("tabular")
class TabularDataLoader(DataLoader):
    """DataLoader for retrieving data from a tabular file format (e.g., CSV, Parquet)"""

    signal_name_help = (
        "Use the column names in the file. Leave this field empty to load all columns."
    )

    @classmethod
    def sample_data_type(cls) -> type[TimeSeriesFileData]:
        return TimeSeriesFileData

    @pydantic.validate_call
    def get_sample(
        self,
        sample: Sample,
        params: DataParams,
        time_min: float | None = None,
        time_max: float | None = None,
        min_time_step: float | None = None,
        **kwargs,
    ) -> MultiVariateTimeSeriesData:
        if not isinstance(sample.data, TimeSeriesFileData):
            raise TypeError(
                f"Expected sample data of type 'TimeSeriesFileData' but got '{type(sample.data)}'"
            )

        item: TimeSeriesFileData = sample.data
        file_path = pathlib.Path(item.file_name).resolve()

        if not file_path.exists():
            raise FileNotFoundError(f"Could not find file at '{file_path}'")

        if file_path.suffix == ".csv":
            df = pd.read_csv(file_path, usecols=item.signal_names)
        elif file_path.suffix == ".tsv":
            df = pd.read_csv(file_path, sep="\t", usecols=item.signal_names)
        elif file_path.suffix == ".parquet":
            df = pd.read_parquet(file_path, columns=item.signal_names)
        elif file_path.suffix == ".json":
            df = pd.read_json(file_path)
            df = df[item.signal_names]
        elif file_path.suffix == ".xlsx":
            df = pd.read_excel(file_path, usecols=item.signal_names)
        elif file_path.suffix == ".feather":
            df = pd.read_feather(file_path, columns=item.signal_names)
        else:
            raise ValueError(f"Unsupported file format {file_path.suffix}")

        df = df.fillna(0)

        df.index = pd.to_timedelta(df.index, unit="s")
        mean_diff = df.index.to_series().diff().dropna().mean().total_seconds()

        if min_time_step is not None and mean_diff < min_time_step:
            df = df.resample(rule=f"{min_time_step}s").interpolate(method="linear")

        if time_min is not None:
            df = df[df.index >= pd.to_timedelta(time_min, unit="s")]

        if time_max is not None:
            df = df[df.index <= pd.to_timedelta(time_max, unit="s")]

        data = df.to_dict(orient="list")
        time = df.index.total_seconds().to_list()

        results = {}
        for key, value in data.items():
            results[key] = TimeSeriesData(time=time, values=value)

        return MultiVariateTimeSeriesData(values=results)


def _combine_signals(
    results: dict[str, TimeSeriesData | Profile2DData | None],
    none_loaded_message: str,
    mixed_types_message: str,
) -> MultiVariateTimeSeriesData | MultiProfile2DData:
    """Package loaded signals, keeping `None` for any that could not be loaded."""
    loaded = [value for value in results.values() if value is not None]
    if not loaded:
        raise DataLoaderError(none_loaded_message)

    if all(isinstance(value, TimeSeriesData) for value in loaded):
        return MultiVariateTimeSeriesData(values=results)
    elif all(isinstance(value, Profile2DData) for value in loaded):
        return MultiProfile2DData(values=results)
    raise DataLoaderError(mixed_types_message)


@LoaderRegistry.register("uda")
class UDADataLoader(DataLoader):
    """DataLoader for retrieving data using the UDA access layer"""

    signal_name_help = (
        "Use MAST or MAST-U signal names or aliases from UDA. All signals must be "
        "time series or all signals must be 2D profiles. Do not mix them."
    )
    min_signal_names = 1
    supports_latest_shot = True

    @classmethod
    def sample_data_type(self) -> type[ShotData]:
        return ShotData

    @classmethod
    def latest_shot(cls) -> int:
        return _uda_latest_shot()

    def get_sample(
        self,
        sample: Sample,
        params: DataParams,
        time_min: float | None = None,
        time_max: float | None = None,
        min_time_step: float | None = None,
        **kwargs,
    ) -> MultiVariateTimeSeriesData | MultiProfile2DData:
        if not isinstance(sample.data, ShotData):
            raise TypeError(
                f"Expected sample data of type 'ShotData' but got '{type(sample.data)}'"
            )
        if not params.name == "identity":
            raise TypeError(f"Expected blank parameters, but got '{params.name}'")

        sample_data: ShotData = sample.data

        results = {}
        for name in sample_data.signal_names:
            try:
                item = _get_uda_signal(
                    name, sample.shot_id, time_min, time_max, min_time_step
                )
                results[name] = item
            except Exception:  # noqa: BLE001 -- one bad signal should not fail the whole multi-signal load
                results[name] = None

        return _combine_signals(
            results,
            f"Could not load any signals for shot ID '{sample.shot_id}'. Check UDA connectivity and signal names.",
            f"Mixed data types found for shot ID '{sample.shot_id}'. Check UDA signal names to ensure they all correspond to the same type of data (e.g., all time series or all 2D profiles).",
        )


def _uda_latest_shot() -> int:
    return int(pyuda.Client().latest_shot())


@lru_cache(maxsize=128)
def _get_uda_signal(
    name: str,
    shot_id: int,
    time_min: float | None = None,
    time_max: float | None = None,
    min_time_step: float | None = None,
) -> Profile2DData | TimeSeriesData:
    ds = xr.open_dataset(f"uda://{name}:{shot_id}", engine="uda")
    ds = ds.sel(time=slice(time_min, time_max))

    time = ds["time"].values
    if (
        min_time_step is not None
        and len(time) > 1
        and np.diff(time).mean() < min_time_step
    ):
        time = ds["time"].values
        time_base = np.arange(time[0], time[-1], min_time_step)
        ds = ds.interp(time=time_base, method="linear")

    if len(ds.data.shape) == 1:
        data = ds["data"].values
        time = ds["time"].values

        item = TimeSeriesData(time=time, values=data)
        return item
    elif len(ds.data.shape) == 2:
        time = ds["time"].values
        dim_1 = ds[ds.data.dims[1]].values
        data = ds["data"].values

        item = Profile2DData(time=time, dim_1=dim_1, values=data)
        return item
    else:
        raise DataLoaderError(
            f"Unsupported data shape {ds.data.shape} for signal '{name}'"
        )


@LoaderRegistry.register("uda_camera")
class UDACameraDataLoader(DataLoader):
    """DataLoader for retrieving camera image data using the UDA access layer"""

    signal_name_help = "Use exactly one MAST or MAST-U camera signal name from UDA."
    min_signal_names = 1
    max_signal_names = 1
    supports_latest_shot = True

    @classmethod
    def sample_data_type(self) -> type[ShotData]:
        return ShotData

    @classmethod
    def latest_shot(cls) -> int:
        return _uda_latest_shot()

    def get_sample(
        self,
        sample: Sample,
        params: ImageParams,
        **kwargs,
    ) -> ImageData:
        if not isinstance(sample.data, ShotData):
            raise TypeError(
                f"Expected sample data of type 'ShotData' but got '{type(sample.data)}'"
            )

        sample_data: ShotData = sample.data

        if len(sample_data.signal_names) != 1:
            raise ValueError("UDA Camera DataLoader expects exactly one signal name.")

        signal_name = sample_data.signal_names[0]
        try:
            if params.frame is None:
                params.frame = 0  # Default to first frame if not specified

            try:
                signal = xr.open_dataset(
                    f"uda://{signal_name}:{sample.shot_id}",
                    engine="uda",
                    frame_number=params.frame,
                )
            except RuntimeError as e:
                metadata_signal = xr.open_dataset(
                    f"uda://{signal_name}:{sample.shot_id}",
                    engine="uda",
                    frame_number=0,
                )
                n_frames = metadata_signal["data"].attrs.get("n_frames")
                if not isinstance(n_frames, (int, np.integer)):
                    raise ValueError("UDA image metadata does not contain n_frames")

                if params.frame < 0 or params.frame >= n_frames:
                    raise FrameNotFoundError(
                        f"Frame {params.frame} unavailable for image signal "
                        f"'{signal_name}' and shot ID '{sample.shot_id}'."
                    ) from e
                raise

            image_array = signal["data"].values
            image_array = np.squeeze(image_array)

            # Ensure at least 2D for Pillow (squeeze can reduce to 0D or 1D for tiny images)
            if image_array.ndim == 0:
                image_array = image_array.reshape(1, 1)
            elif image_array.ndim == 1:
                if image_array.shape[0] in (3, 4):
                    image_array = image_array.reshape(1, 1, -1)  # single pixel RGB/RGBA
                else:
                    image_array = image_array.reshape(-1, 1)  # 1D grayscale strip

            # Convert uint16 to uint8, scaled by the camera's declared bit depth.
            if image_array.dtype == np.uint16:
                bit_depth = signal["data"].attrs.get("depth")
                if bit_depth:
                    max_value = 2**bit_depth - 1
                    scaled = image_array.astype(np.float64) * (255 / max_value)
                    image_array = np.clip(scaled, 0, 255).astype(np.uint8)
                else:
                    image_array = np.clip(image_array, 0, 255).astype(np.uint8)

            im = Image.fromarray(image_array)
            buffer = io.BytesIO()
            im.save(buffer, format="PNG")
            buffer.seek(0)
            png_bytes = buffer.getvalue()

            return ImageData(
                frame=str(params.frame),
                values=(
                    list(png_bytes)
                    if params.return_raw
                    else base64.b64encode(png_bytes).decode()
                ),
            )
        except FrameNotFoundError:
            raise
        except Exception as e:
            raise DataLoaderError(
                f"Could not load image signal '{signal_name}' for shot ID '{sample.shot_id}': {e}"
            ) from e


@LoaderRegistry.register("sal")
class SALDataLoader(DataLoader):
    """DataLoader for retrieving data using the SAL access layer"""

    signal_name_help = (
        "Use the JET SAL path that follows pulse/<shot_id>/, in the format "
        "ppf/signal/<owner>/<dda>/<dtype>."
    )
    min_signal_names = 1
    supports_latest_shot = True

    @classmethod
    def sample_data_type(self) -> type[ShotData]:
        return ShotData

    @classmethod
    def latest_shot(cls) -> int:
        _check_sal_credentials()
        client = SALClient(host=os.environ["SAL_HOST"])
        client.prompt_for_password = False
        pulses = [
            int(branch) for branch in client.list("/pulse").branches if branch.isdigit()
        ]
        if not pulses:
            raise DataLoaderError("SAL returned no pulse numbers.")
        return max(pulses)

    def get_sample(
        self,
        sample: Sample,
        params: DataParams,
        time_min: float | None = None,
        time_max: float | None = None,
        min_time_step: float | None = None,
        **kwargs,
    ) -> MultiVariateTimeSeriesData | MultiProfile2DData:
        assert isinstance(sample.data, ShotData), "Sample data must be of type ShotData"
        sample_data: ShotData = sample.data

        if not params.name == "identity":
            raise TypeError(f"Expected blank parameters, but got '{params.name}'")

        _check_sal_credentials()

        results = {}
        for name in sample_data.signal_names:
            try:
                item = _get_sal_signal(
                    name=name,
                    shot_id=sample.shot_id,
                    time_min=time_min,
                    time_max=time_max,
                    min_time_step=min_time_step,
                )
                results[name] = item
            except Exception:  # noqa: BLE001 -- one bad signal should not fail the whole multi-signal load
                results[name] = None

        return _combine_signals(
            results,
            f"Could not load any signals for shot ID '{sample.shot_id}' from SAL. Check SAL connectivity and signal names.",
            f"Mixed data types found for shot ID '{sample.shot_id}' from SAL. Check signal names to ensure they all correspond to the same type of data (e.g., all time series or all 2D profiles).",
        )


def _check_sal_credentials() -> None:
    if not Path("~/.sal/credentials").expanduser().exists():
        raise DataLoaderError(
            "SAL authentication credentials not found. Please set up SAL credentials at '~/.sal/credentials' to use the SAL data loader."
        )


@lru_cache(maxsize=128)
def _get_sal_signal(
    name: str,
    shot_id: int,
    time_min: float | None = None,
    time_max: float | None = None,
    min_time_step: float | None = None,
) -> Profile2DData | TimeSeriesData:
    full_name = f"pulse/{shot_id}/{name}"
    ds = xr.open_dataset(
        f"sal://{full_name}", engine="sal", host=os.environ["SAL_HOST"]
    )
    ds = ds.sel(time=slice(time_min, time_max))

    time = ds["time"].values
    if (
        min_time_step is not None
        and len(time) > 1
        and np.diff(time).mean() < min_time_step
    ):
        time_base = np.arange(time[0], time[-1], min_time_step)
        ds = ds.interp(time=time_base, method="linear")

    if len(ds.data.shape) == 1:
        data = ds["data"].values
        time = ds["time"].values

        item = TimeSeriesData(time=time, values=data)
        return item
    elif len(ds.data.shape) == 2:
        time = ds["time"].values
        dim_1 = ds[ds.data.dims[1]].values
        data = ds["data"].values

        item = Profile2DData(time=time, dim_1=dim_1, values=data)
        return item
    else:
        raise DataLoaderError(
            f"Unsupported data shape {ds.data.shape} for signal '{name}'"
        )


@LoaderRegistry.register("fair_mast")
class FAIRMASTDataLoader(DataLoader):
    signal_name_help = (
        "Use the <group>/<variable> path of the signal in the FAIR MAST Level 2 "
        "shot file."
    )
    min_signal_names = 1

    @classmethod
    def sample_data_type(self) -> type[ShotData]:
        return ShotData

    def get_sample(
        self,
        sample: Sample,
        params: DataParams,
        time_min: float | None = None,
        time_max: float | None = None,
        min_time_step: float | None = None,
        **kwargs,
    ) -> MultiVariateTimeSeriesData | MultiProfile2DData:
        assert isinstance(sample.data, ShotData), "Sample data must be of type ShotData"
        sample_data: ShotData = sample.data

        results = _get_fair_mast_signals(
            file_path=f"https://s3.echo.stfc.ac.uk/mast/level2/shots/{sample.shot_id}.zarr",
            signal_names=tuple(sample_data.signal_names),
            time_min=time_min,
            time_max=time_max,
            min_time_step=min_time_step,
        )
        return results


@lru_cache(maxsize=128)
def _get_fair_mast_signals(
    file_path: str,
    signal_names: tuple[str],
    time_min: float | None = None,
    time_max: float | None = None,
    min_time_step: float | None = None,
) -> MultiVariateTimeSeriesData | MultiProfile2DData:
    kwargs = {"chunks": None}
    # Disable default index creation if supported, to avoid performance issues on large datasets
    sig = inspect.signature(xr.open_dataset)
    if "create_default_indexes" in sig.parameters:
        kwargs["create_default_indexes"] = False

    data_tree = xr.open_datatree(file_path, **kwargs)

    results = {}
    for name in signal_names:
        try:
            ds = data_tree[name]
        except KeyError:
            results[name] = None
            continue

        ds = ds.sel(time=slice(time_min, time_max))

        time = ds["time"].values

        if (
            min_time_step is not None
            and len(time) > 1
            and np.diff(time).mean() < min_time_step
        ):
            time_base = np.arange(time[0], time[-1], min_time_step)
            ds = ds.interp(time=time_base, method="linear")

        if len(ds.data.shape) == 1:
            data = ds.values
            time = ds["time"].values

            item = TimeSeriesData(time=time, values=data)
            results[name] = item
        elif len(ds.data.shape) == 2:
            dim_1_name = next(dim for dim in ds.dims if dim != "time")
            ds = ds.transpose("time", dim_1_name)
            time = ds["time"].values
            dim_1 = ds[dim_1_name].values
            values = ds.values

            item = Profile2DData(time=time, dim_1=dim_1, values=values)
            results[name] = item
        else:
            raise DataLoaderError(
                f"Unsupported data shape {ds.data.shape} for signal '{name}'"
            )

    return _combine_signals(
        results,
        f"Could not load any signals from FAIR-MAST file at '{file_path}'. Check signal names and file accessibility.",
        f"Mixed data types found for file '{file_path}'. Check signal names to ensure they all correspond to the same type of data (e.g., all time series or all 2D profiles).",
    )


DEFUSE_SIGNAL_GROUP = re.compile(r"^(?P<name>.+)_v(?P<version>\d+)$")


@LoaderRegistry.register("defuse")
class DefuseDataLoader(DataLoader):
    """DataLoader for retrieving time series signals from DEFUSE HDF5 output files"""

    signal_name_help = (
        "Use DEFUSE signal names from the SIG group, for example IPLA, ZMAG or "
        "ZMAG_v2. A name without a version loads the latest version. Leave this "
        "field empty to load all signals."
    )

    @classmethod
    def sample_data_type(cls) -> type[DefuseFileData]:
        return DefuseFileData

    def get_sample(
        self,
        sample: Sample,
        params: DataParams,
        time_min: float | None = None,
        time_max: float | None = None,
        min_time_step: float | None = None,
        **kwargs,
    ) -> MultiVariateTimeSeriesData:
        if not isinstance(sample.data, DefuseFileData):
            raise TypeError(
                f"Expected sample data of type 'DefuseFileData' but got '{type(sample.data)}'"
            )
        if not params.name == "identity":
            raise TypeError(f"Expected blank parameters, but got '{params.name}'")

        sample_data: DefuseFileData = sample.data
        if sample_data.protocol != "file":
            raise DataLoaderError(
                f"DEFUSE data loader only supports local files, but got protocol '{sample_data.protocol}'"
            )

        file_path = pathlib.Path(sample_data.file_name).expanduser().resolve()
        if not file_path.exists():
            raise FileNotFoundError(f"Could not find file at '{file_path}'")

        result = _get_defuse_signals(
            file_path=str(file_path),
            signal_names=(
                tuple(sample_data.signal_names) if sample_data.signal_names else None
            ),
            time_min=time_min,
            time_max=time_max,
            min_time_step=min_time_step,
        )
        if not isinstance(result, MultiVariateTimeSeriesData):
            raise DataLoaderError(
                f"Expected time series data from DEFUSE file '{file_path}'"
            )
        return result


def _latest_defuse_groups(signal_group: h5py.Group) -> dict[str, str]:
    """Map each base signal name to the HDF5 group holding its highest version."""
    latest: dict[str, tuple[int, str]] = {}
    for group_name, group in signal_group.items():
        if not (
            isinstance(group, h5py.Group) and "signal" in group and "time" in group
        ):
            continue
        match = DEFUSE_SIGNAL_GROUP.match(group_name)
        name, version = (
            (match["name"], int(match["version"])) if match else (group_name, 0)
        )
        if name not in latest or version > latest[name][0]:
            latest[name] = (version, group_name)
    return {name: group_name for name, (_, group_name) in latest.items()}


def _read_defuse_signal(
    group: h5py.Group,
    time_min: float | None,
    time_max: float | None,
    min_time_step: float | None,
) -> TimeSeriesData:
    time = np.asarray(group["time"][()], dtype=np.float64).ravel()
    values = np.asarray(group["signal"][()], dtype=np.float64).ravel()
    if time.shape != values.shape:
        raise DataLoaderError(
            f"Signal '{group.name}' has {values.size} values but {time.size} time points"
        )

    keep = np.isfinite(time) & np.isfinite(values)
    if time_min is not None:
        keep &= time >= time_min
    if time_max is not None:
        keep &= time <= time_max
    time = time[keep]
    values = values[keep]

    if (
        min_time_step is not None
        and len(time) > 1
        and np.diff(time).mean() < min_time_step
    ):
        time_base = np.arange(time[0], time[-1], min_time_step)
        values = np.interp(time_base, time, values)
        time = time_base

    return TimeSeriesData(time=time.tolist(), values=values.tolist())


@lru_cache(maxsize=128)
def _get_defuse_signals(
    file_path: str,
    signal_names: tuple[str, ...] | None,
    time_min: float | None = None,
    time_max: float | None = None,
    min_time_step: float | None = None,
) -> MultiVariateTimeSeriesData | MultiProfile2DData:
    results: dict[str, TimeSeriesData | Profile2DData | None] = {}
    with h5py.File(file_path, "r") as h5_file:
        signal_group = h5_file.get("SIG")
        if not isinstance(signal_group, h5py.Group):
            raise DataLoaderError(f"No 'SIG' group found in DEFUSE file '{file_path}'")

        latest = _latest_defuse_groups(signal_group)
        requested = sorted(latest) if signal_names is None else list(signal_names)

        for name in requested:
            group_name = latest.get(name)
            if group_name is None and isinstance(signal_group.get(name), h5py.Group):
                group_name = name
            if group_name is None:
                results[name] = None
                continue
            try:
                results[name] = _read_defuse_signal(
                    signal_group[group_name], time_min, time_max, min_time_step
                )
            except Exception:  # noqa: BLE001 -- one bad signal should not fail the whole multi-signal load
                results[name] = None

    return _combine_signals(
        results,
        f"Could not load any signals from DEFUSE file '{file_path}'. Check the signal names.",
        f"Mixed data types found in DEFUSE file '{file_path}'.",
    )
