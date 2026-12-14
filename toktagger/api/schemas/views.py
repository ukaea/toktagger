from enum import Enum
from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

from toktagger.api.schemas import ConfiguredModel


class ViewType(str, Enum):
    IDENTITY = "identity"
    PROFILE_2D = "profile_2d"


class STFTWindow(str, Enum):
    HANN = "hann"
    HAMMING = "hamming"
    BLACKMAN = "blackman"
    BOXCAR = "boxcar"


MAX_STFT_NPERSEG = 16384
MAX_STFT_NFFT = 65536
MAX_STFT_OUTPUT_SIZE = 20_000_000


class STFTParams(BaseModel):
    nperseg: int = Field(256, ge=2, le=MAX_STFT_NPERSEG)
    noverlap: int = Field(128, ge=0)
    window: STFTWindow = STFTWindow.HANN
    nfft: int | None = Field(None, le=MAX_STFT_NFFT)

    @model_validator(mode="after")
    def check_segment_lengths(self) -> Self:
        if self.noverlap >= self.nperseg:
            raise ValueError("noverlap must be less than nperseg")
        if self.nfft is not None and self.nfft < self.nperseg:
            raise ValueError("nfft must be greater than or equal to nperseg")
        return self


class ViewParams(ConfiguredModel):
    name: Literal[ViewType.IDENTITY] = ViewType.IDENTITY


class Profile2DViewParams(ViewParams):
    name: Literal[ViewType.PROFILE_2D] = ViewType.PROFILE_2D
    signal_name: str
    time_min: float | None = None
    time_max: float | None = None
    dim_1_min: float | None = None
    dim_1_max: float | None = None
    values_min: float | None = None
    values_max: float | None = None
    log_scale: bool = False
    stft: STFTParams = Field(default_factory=STFTParams)


ViewParamTypes = ViewParams | Profile2DViewParams
