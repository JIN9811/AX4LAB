"""Run inside the ROS75 search image alongside the real-worker regression."""
import os
import sys
from pathlib import Path
from types import SimpleNamespace
import pytest

pytest.importorskip('rclpy')
if os.environ.get('ROS_DOMAIN_ID') != '75':pytest.skip('ROS75 adapter only',allow_module_level=True)
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from search import SimSearch


def test_collision_sync_keeps_physx_closing_target():
    calls=[]
    node=SimpleNamespace(pick_check=lambda:calls.append('fresh_actual_state'),
                         pick_gripper_model=object())
    SimSearch.sync_pick_gripper(node)
    assert calls==['fresh_actual_state']


def test_collision_sync_does_not_mask_invalid_feedback():
    def stale():raise RuntimeError('stale')
    with pytest.raises(RuntimeError,match='stale'):
        SimSearch.sync_pick_gripper(SimpleNamespace(pick_check=stale))
