"""Complementary affinities for the resident planner and ROS publisher."""
import os
from pathlib import Path


def cpu_partition(cpu_root=Path('/sys/devices/system/cpu')):
    """Keep one fast CPU free per large cluster within the inherited mask."""
    if not hasattr(os, 'sched_getaffinity'):
        return set(), set()
    clusters = {}
    try:
        allowed = os.sched_getaffinity(0)
        for cpu in allowed:
            folder = cpu_root / f'cpu{cpu}'
            cluster = (folder / 'topology/cluster_id').read_text().strip()
            peak = int((folder / 'cpufreq/cpuinfo_max_freq').read_text())
            clusters.setdefault(cluster, []).append((peak, cpu))
    except (OSError, ValueError):
        return set(), set()
    reserved = {max(group)[1] for group in clusters.values() if len(group) >= 10}
    return (allowed - reserved if reserved else set()), reserved


def bind_feedback_publisher(cpu_root=Path('/sys/devices/system/cpu')):
    """Run before DDS starts its threads. Never bind the CAN owner."""
    _, reserved = cpu_partition(cpu_root)
    if len(reserved) >= 2 and hasattr(os, 'sched_setaffinity'):
        try:
            os.sched_setaffinity(0, reserved)
        except OSError:
            # An inherited cpuset may change while the owner starts.
            pass
