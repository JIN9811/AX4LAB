"""Keep every coarse hypothesis and its score while bounding query work."""
import math
from pathlib import Path

import numpy as np
import pytest
from scipy.spatial import cKDTree

import printer_registration
from position_registration import local_points


def serial_candidates(sample, tree, seed, heading):
    """Frozen pre-batching search, used only as an equivalence oracle."""
    result = []
    for yaw in seed[2] + np.linspace(-.30, .30, 7):
        for dx in np.linspace(-.09, .09, 7):
            for dy in np.linspace(-.09, .09, 7):
                q = seed + [dx, dy, yaw-seed[2]]
                distance = tree.query(local_points(sample, q))[0]
                cost = float(np.mean(np.minimum(distance, .020)**2))
                if heading is not None:
                    angle = math.atan2(math.sin(yaw-heading), math.cos(yaw-heading))
                    cost += .25*(.10*angle)**2
                result.append((cost, q))
    return result


def coarse_candidates(*args):
    implementation = getattr(printer_registration, '_coarse_candidates', None)
    assert callable(implementation), 'Coarse query batching is not implemented'
    return implementation(*args)


class RecordingTree:
    def __init__(self, points):
        self.tree = cKDTree(points)
        self.requests = []

    def query(self, points, **kwargs):
        self.requests.append((points.shape, kwargs.get('workers', 1)))
        return self.tree.query(points, **kwargs)


@pytest.mark.parametrize('fixture', ['printer-partial-base', 'printer-front-skirt'])
@pytest.mark.parametrize('with_heading', [False, True])
def test_recorded_cloud_scores_and_candidate_order_match_serial_search(fixture, with_heading):
    root = Path(__file__).parent
    with np.load(root/'tests/data'/f'{fixture}.npz') as frame:
        base, seed = frame['base'], frame['seed']
    with np.load(root/'registration/printer.npz') as data:
        reference = data['points']
    lower = (reference[:, 2] < .105) & ((abs(reference[:, 0]) > .17) | (abs(reference[:, 1]) > .17))
    sample = base[::max(1, len(base)//600)]
    heading = float(seed[2] + .07) if with_heading else None
    tree = RecordingTree(reference[lower])
    expected = serial_candidates(sample, tree.tree, seed, heading)
    actual = coarse_candidates(sample, tree, seed, heading)
    np.testing.assert_array_equal([v[0] for v in actual], [v[0] for v in expected])
    np.testing.assert_array_equal([v[1] for v in actual], [v[1] for v in expected])
    np.testing.assert_array_equal(min(actual, key=lambda v: v[0])[1], min(expected, key=lambda v: v[0])[1])
    # This is the performance/resource boundary: keep all 343 candidates,
    # submit bounded batches to the real tree, and limit CPU parallelism.
    assert sum(shape[0] for shape, _ in tree.requests) == 343
    assert all(len(shape) == 3 and 1 <= shape[0] <= 64 for shape, _ in tree.requests)
    assert all(workers == 4 for _, workers in tree.requests)


def test_equal_costs_keep_the_first_original_candidate():
    result = coarse_candidates(np.array([[10., 10., 10.]]), cKDTree([[0., 0., 0.]]), np.zeros(3), None)
    assert len(result) == 343
    assert all(cost == .0004 for cost, _ in result)
    np.testing.assert_array_equal(min(result, key=lambda v: v[0])[1], [-.09, -.09, -.30])


def test_query_failure_propagates_without_returning_a_saved_pose():
    class FailedTree:
        def query(self, points, **kwargs):
            raise RuntimeError('Query failed')

    with pytest.raises(RuntimeError, match='Query failed'):
        coarse_candidates(np.ones((3, 3)), FailedTree(), np.zeros(3), None)
