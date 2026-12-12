"""Real ROS logger regression: accepted then rejected menu requests must not crash."""
from types import SimpleNamespace as N
import threading
import pytest
pytest.importorskip('rclpy')
from rclpy.logging import get_logger
from place_target import PlaceTarget
from scale_replay import ScaleReplayMenu

@pytest.mark.parametrize('menu',['point','scale'])
def test_accept_then_reject_uses_separate_ros_logging_callsites(menu):
    replies=iter([(True,'accepted'),(False,'busy')]);commands=[]
    logger=get_logger('menu-regression-'+menu)
    def command(op):commands.append(op);return next(replies)
    n=N(command=command,get_logger=lambda:logger,lock=threading.RLock(),scale_replay_track=None,
        scale_replay_pub=N(publish=lambda msg:None))
    if menu=='point':call=lambda:PlaceTarget.place_menu_command(n,'place_held_face')
    else:call=lambda:ScaleReplayMenu.pick_place_from_scale(n,None)
    assert call()==(True,'accepted')
    assert call()==(False,'busy')
    assert len(commands)==2
