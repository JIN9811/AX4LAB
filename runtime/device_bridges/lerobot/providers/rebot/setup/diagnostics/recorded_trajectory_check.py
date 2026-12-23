"""Match q and dq/dt against captured offline outputs at their original sample times."""
import csv
import json
import math
import os
from pathlib import Path

import pytest
from rebot_vr_mock import local_trajectory

FIXTURES = Path(__file__).parent / "fixtures/local-replay"


@pytest.mark.parametrize("side", ["left", "right"])
def test_recorded_moveit_trajectory(side):
    root = Path(os.environ["REBOT_REGRESSION_VR_ROOT"])
    assert Path(local_trajectory.__file__).resolve().is_relative_to(root / "src")
    data = json.loads((FIXTURES / f"{side}.json").read_text())
    assert data["names"] == [f"{side}_joint{i}" for i in range(1, 7)]
    trajectory = local_trajectory.Trajectory(data["points"])
    with (FIXTURES / f"{side}.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 65
    times = [float(row["elapsed_s"]) for row in rows]
    assert 0 <= times[0] < 0.01 and times[-1] >= trajectory.duration
    assert all(a < b for a, b in zip(times, times[1:]))
    for row, elapsed in zip(rows, times):
        q, v = trajectory.sample(elapsed)
        for values, column in ((q, "q{}_rad"), (v, "v{}_rad_s")):
            expected = [float(row[column.format(i)]) for i in range(1, 7)]
            assert all(math.isfinite(n) for n in expected)
            assert values == pytest.approx(expected, rel=0, abs=1e-9), (side, elapsed, column)
