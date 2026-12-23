"""Preserve view samples/order while overlapping only independent GPU/CPU work."""
from pathlib import Path
import sys
import threading

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))


def pipeline():
    import graspnet_pipeline
    return graspnet_pipeline


def test_prefetch_starts_next_view_before_consumer_finishes_and_retains_order():
    started = threading.Event()
    release = threading.Event()

    def predict(view):
        if view == 1:
            started.set()
            assert release.wait(2)
        return view * 10

    with pipeline().prefetch_views(predict, range(4)) as results:
        assert next(results) == 0
        try:
            assert started.wait(2), 'Next GPU view must overlap the current CPU filter'
        finally:
            release.set()
        assert list(results) == [10, 20, 30]


def test_prefetch_bounds_work_and_joins_worker_when_consumer_fails():
    started = threading.Event()
    worker = []
    produced = []

    def inputs():
        for view in range(60):
            produced.append(view)
            yield view

    def predict(view):
        worker.append(threading.current_thread())
        if view == 1:
            started.set()
        return view

    with pytest.raises(ValueError, match='collision failed'):
        with pipeline().prefetch_views(predict, inputs()) as results:
            assert next(results) == 0
            assert started.wait(2)
            raise ValueError('collision failed')
    assert produced == [0, 1]
    assert all(not thread.is_alive() for thread in worker)


def test_prefetch_propagates_inference_error_without_skipping_a_view():
    worker = []

    def predict(view):
        worker.append(threading.current_thread())
        if view == 1:
            raise RuntimeError('GPU inference failed')
        return view

    with pytest.raises(RuntimeError, match='GPU inference failed'):
        with pipeline().prefetch_views(predict, range(3)) as results:
            assert next(results) == 0
            next(results)
    assert all(not thread.is_alive() for thread in worker)


def test_prefetch_empty_input_and_sequential_fallback():
    with pipeline().prefetch_views(lambda x: x, []) as results:
        assert list(results) == []
    current = threading.current_thread()
    with pipeline().prefetch_views(lambda x: (threading.current_thread(), x), range(3), enabled=False) as results:
        assert list(results) == [(current, 0), (current, 1), (current, 2)]


@pytest.mark.parametrize('tilts', [False, True])
def test_views_keep_original_rng_draws_rotation_order_and_all_20000_points(tilts):
    # These initial draws include the pre-loop draw, even when tilts resample it.
    xyz = np.column_stack([np.arange(10), np.zeros(10), np.ones(10)]).astype(np.float32)
    views = list(pipeline().sample_views(xyz, 12, tilts))
    assert len(views) == (60 if tilts else 12)
    assert all(sample.shape == (20000, 3) and sample.dtype == np.float32 for _, sample in views)
    first_indices = [2, 5, 4, 9, 4, 7, 4, 8] if tilts else [8, 6, 5, 2, 3, 0, 0, 0]
    np.testing.assert_array_equal(views[0][1][:8], xyz[first_indices])
    # Yaw advances fastest; +30 degrees around Z is the second view.
    yaw30 = np.array([[np.sqrt(3) / 2, -.5, 0], [.5, np.sqrt(3) / 2, 0], [0, 0, 1]], dtype=np.float32)
    np.testing.assert_allclose(views[1][0], yaw30, atol=1e-7)
    next_indices = [9, 9, 0, 4, 5, 6, 3, 4] if tilts else first_indices
    np.testing.assert_array_equal(views[1][1][:8], xyz[next_indices] @ yaw30.T)
    if tilts:
        for index, angle in [(12, 25), (24, -25), (36, 45), (48, -45)]:
            c, s = np.cos(np.deg2rad(angle)), np.sin(np.deg2rad(angle))
            np.testing.assert_allclose(views[index][0], [[1, 0, 0], [0, c, -s], [0, s, c]], atol=1e-7)
