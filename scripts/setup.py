import sys
from argparse import ArgumentParser
from pathlib import Path

from toktagger.api.config import settings
from toktagger.client import TokTaggerClient
from toktagger.client.exceptions import TokTaggerClientError
from toktagger.api.schemas.projects import ProjectIn
from toktagger.api.schemas.samples import SampleIn
from toktagger.api.schemas.samples import (
    ShotData,
    TimeSeriesFileData,
    ImageFileData,
)

BASE_URL = f"http://{settings.server.host}:{settings.server.port}"


def main():
    parser = ArgumentParser()
    parser.add_argument(
        "-b",
        "--base-path",
        default="./data/test",
        type=str,
        help="Base path for remote data files",
    )
    parser.add_argument(
        "--url",
        default=BASE_URL,
        help="Base URL of the TokTagger API",
    )
    args = parser.parse_args()

    base_path = Path(args.base_path)

    shot_files = Path("./data/test/summary").glob("*.parquet")
    shot_files = list(shot_files)
    shot_ids = [int(path.stem) for path in shot_files]

    with TokTaggerClient(base_url=args.url) as client:
        uda_disruption_project = client.create_project(
            ProjectIn(
                name="UDA Disruption Project",
                task="time-series",
                query_strategy="sequential",
                data_loader="uda",
            )
        )
        uda_disruption_project.create_samples(
            [
                SampleIn(
                    shot_id=shot_id,
                    data=ShotData(
                        protocol="uda",
                        signal_names=["ip", "ANE_DENSITY", "/xsx/HCAM/L/7"],
                    ),
                )
                for shot_id in shot_ids
            ]
        )

        local_elm_project = client.create_project(
            ProjectIn(
                name="Local ELM Project",
                task="time-series",
                query_strategy="sequential",
                data_loader="tabular",
            )
        )
        local_elm_project.create_samples(
            [
                SampleIn(
                    shot_id=shot_id,
                    data=TimeSeriesFileData(
                        file_name=str(base_path / "summary" / f"{shot_id}.parquet"),
                        protocol="file",
                        type="parquet",
                    ),
                )
                for shot_id in shot_ids
            ]
        )

        shot_files = Path("./data/test/mhd").glob("*.parquet")
        shot_files = list(shot_files)
        shot_ids = [int(path.stem) for path in shot_files]

        local_mhd_project = client.create_project(
            ProjectIn(
                name="Local MHD Project",
                task="profile-2d",
                query_strategy="random",
                data_loader="tabular",
            )
        )
        local_mhd_project.create_samples(
            [
                SampleIn(
                    shot_id=shot_id,
                    data=TimeSeriesFileData(
                        file_name=str(base_path / "mhd" / f"{shot_id}.parquet"),
                        protocol="file",
                        type="parquet",
                        signal_names=["mirnov", "saddle_0"],
                    ),
                )
                for shot_id in shot_ids
            ]
        )

        uda_mhd_project = client.create_project(
            ProjectIn(
                name="UDA MHD Project",
                task="profile-2d",
                query_strategy="sequential",
                data_loader="uda",
                min_time_step=1e-6,
            )
        )
        uda_mhd_project.create_samples(
            [
                SampleIn(
                    shot_id=52583,
                    data=ShotData(
                        protocol="uda",
                        signal_names=[
                            "/XMB/SANX13-01/CH13",
                            "/XMB/SANX13-01/CH14",
                            "/XMB/SANX13-01/CH15",
                        ],
                    ),
                )
            ]
        )

        local_video_project = client.create_project(
            ProjectIn(
                name="Frame Project",
                task="video",
                query_strategy="random",
                data_loader="image",
            )
        )
        local_video_project.create_samples(
            [
                SampleIn(
                    shot_id=10101,
                    data=ImageFileData(
                        file_name=str(Path("./data/test/video/") / "10101"),
                        protocol="file",
                        type="png",
                    ),
                )
            ]
        )

        # JET data
        jet_disruption_project = client.create_project(
            ProjectIn(
                name="SAL Disruption Project",
                task="time-series",
                query_strategy="sequential",
                data_loader="sal",
                time_min=38,
                time_max=None,
                min_time_step=0.0001,
            )
        )
        jet_disruption_project.create_samples(
            [
                SampleIn(
                    shot_id=87737,
                    data=ShotData(
                        protocol="sal",
                        signal_names=["ppf/signal/jetppf/magn/ipla"],
                    ),
                )
            ]
        )

        mast_disruption_project = client.create_project(
            ProjectIn(
                name="FAIR MAST Project",
                task="time-series",
                query_strategy="sequential",
                data_loader="fair_mast",
            )
        )
        mast_disruption_project.create_samples(
            [
                SampleIn(
                    shot_id=30421,
                    data=ShotData(
                        protocol="fair_mast",
                        signal_names=["magnetics/ip"],
                    ),
                )
            ]
        )

        mast_video_project = client.create_project(
            ProjectIn(
                name="UDA Camera Frame Project",
                task="video",
                query_strategy="random",
                data_loader="uda_camera",
            )
        )
        mast_video_project.create_samples(
            [
                SampleIn(
                    shot_id=30421,
                    data=ShotData(
                        protocol="uda_camera",
                        signal_names=["rbb"],
                    ),
                )
            ]
        )

    print("Projects and samples created successfully.")


if __name__ == "__main__":
    try:
        main()
    except TokTaggerClientError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
