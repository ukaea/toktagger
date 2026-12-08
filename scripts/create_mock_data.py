import random
import sys
from argparse import ArgumentParser
from pathlib import Path

import numpy
import pandas as pd

from toktagger.api.config import settings
from toktagger.api.schemas.annotations import TimePointBatch
from toktagger.api.schemas.projects import ProjectIn
from toktagger.api.schemas.samples import SampleIn, TimeSeriesFileData
from toktagger.client import TokTaggerClient
from toktagger.client.exceptions import TokTaggerClientError

BASE_URL = f"http://{settings.server.host}:{settings.server.port}"


def create_mock_data(base_path: Path, shot_ids: list):
    data = {}
    for shot_id in shot_ids:
        t_ramp_start = random.randint(20, 40)
        t_ramp_end = random.randint(140, 240)
        t_disrupt_start = random.randint(400, 500)

        spike_time = random.randint(1, 5)
        down_time = random.randint(10, 20)

        low = numpy.random.uniform(0, 2, t_ramp_start)

        ramping = random.uniform(0.1, 1) * numpy.arange(
            t_ramp_end - t_ramp_start
        ) + numpy.random.uniform(0, 2, t_ramp_end - t_ramp_start)

        flat = ramping[-1] + numpy.random.uniform(0, 5, t_disrupt_start - t_ramp_end)

        spike = (
            flat[-1]
            + 20 * numpy.arange(spike_time)
            + numpy.random.uniform(0, 2, spike_time)
        )

        down = numpy.linspace(spike[-1], 0, down_time) + numpy.random.uniform(
            0, 2, down_time
        )

        low_2 = numpy.random.uniform(
            0, 2, 600 - (t_disrupt_start + spike_time + down_time)
        )

        current = numpy.concatenate((low, ramping, flat, spike, down, low_2))
        time = 0.02 * numpy.arange(len(current))

        data[shot_id] = {
            "data": {
                "ip": {"values": current.tolist(), "times": time.tolist()},
            },
            "annotations": {
                "ramp_up_start": 0.02 * t_ramp_start,
                "ramp_up_end": 0.02 * t_ramp_end,
                "disruption": 0.02 * t_disrupt_start,
            },
        }
        df = pd.DataFrame(data={"ip": current}, index=time)
        df.to_parquet(base_path.joinpath(f"{shot_id}.parquet"))

    return data, time


def main():
    parser = ArgumentParser()
    parser.add_argument(
        "--url",
        default=BASE_URL,
        help="Base URL of the TokTagger API",
    )
    args = parser.parse_args()

    annotated_shot_ids = list(range(1, 201))
    unannotated_shot_ids = list(range(201, 301))
    sample_path = Path("data/test/mock_disruptions")
    local_data_path = Path(__file__).parents[1] / sample_path

    with TokTaggerClient(base_url=args.url) as client:
        local_data_path.mkdir(parents=True, exist_ok=True)
        data, time = create_mock_data(local_data_path, annotated_shot_ids)
        project = client.create_project(
            ProjectIn(
                name="Mock Disruption Project",
                task="time-series",
                data_loader="tabular",
                query_strategy="uncertainty",
                time_min=-0.1,
                time_max=time[-1],
                min_time_step=0.0001,
            )
        )
        project.create_samples(
            [
                SampleIn(
                    shot_id=shot_id,
                    data=TimeSeriesFileData(
                        file_name=str(sample_path / f"{shot_id}.parquet"),
                        type="parquet",
                        signal_names=["ip"],
                    ),
                    annotations=[
                        TimePointBatch(
                            shot_id=shot_id,
                            label="Disruption",
                            validated=True,
                            time=data[shot_id]["annotations"]["disruption"],
                        )
                    ],
                )
                for shot_id in annotated_shot_ids
            ]
        )

        create_mock_data(local_data_path, unannotated_shot_ids)
        project.create_samples(
            [
                SampleIn(
                    shot_id=shot_id,
                    data=TimeSeriesFileData(
                        file_name=str(sample_path / f"{shot_id}.parquet"),
                        type="parquet",
                        signal_names=["ip"],
                    ),
                )
                for shot_id in unannotated_shot_ids
            ]
        )


if __name__ == "__main__":
    try:
        main()
    except TokTaggerClientError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
