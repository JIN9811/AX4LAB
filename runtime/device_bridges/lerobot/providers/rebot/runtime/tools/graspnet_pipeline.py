"""Bounded view preparation/prefetch; model inference remains batch size one."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import numpy as np


def sample_views(inference_xyz, yaw_samples, sample_tilts):
    from scipy.spatial.transform import Rotation

    rng = np.random.default_rng(0)
    idx = rng.choice(len(inference_xyz), 20000, replace=len(inference_xyz) < 20000)
    tilts = (0, 25, -25, 45, -45) if sample_tilts else (0,)
    rotations = (Rotation.from_euler('x', tilt, degrees=True) *
                 Rotation.from_euler('z', yaw, degrees=True)
                 for tilt in tilts for yaw in np.arange(yaw_samples) * (360 / yaw_samples))
    for view in rotations:
        rotation = view.as_matrix().astype(np.float32)
        if sample_tilts:
            # The initial draw above was also consumed by the original tilted path.
            idx = rng.choice(len(inference_xyz), 20000, replace=len(inference_xyz) < 20000)
        yield rotation, np.asarray(inference_xyz[idx] @ rotation.T, dtype=np.float32)


@contextmanager
def prefetch_views(predict, views, *, enabled=True):
    """Overlap one next prediction with the caller's current CPU filtering.

    Keep a single inference worker and at most one view ahead. The context joins
    it on success, inference failure or consumer failure before releasing model
    resources. No exception retries or candidate reordering are introduced.
    """
    if not enabled:
        yield map(predict, views)
        return

    with ThreadPoolExecutor(max_workers=1, thread_name_prefix='graspnet-view') as executor:
        def results():
            inputs = iter(views)
            try:
                first = next(inputs)
            except StopIteration:
                return
            future = executor.submit(predict, first)
            while True:
                result = future.result()
                try:
                    following = next(inputs)
                except StopIteration:
                    yield result
                    return
                future = executor.submit(predict, following)
                yield result

        iterator = results()
        try:
            yield iterator
        finally:
            iterator.close()
