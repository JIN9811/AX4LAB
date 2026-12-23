from types import SimpleNamespace as NS
from concurrent.futures import Future
import pytest
from grasp_pick import PickMixin


def test_timed_out_request_is_removed_and_reports_which_service_failed():
    future=Future();removed=[];events=[]
    client=NS(srv_name='/apply_planning_scene',wait_for_service=lambda **_:True,
              call_async=lambda _:future,remove_pending_request=removed.append)
    def timeout(*_):raise RuntimeError('ROS request timed out')
    n=NS(await_future=timeout,log=lambda event,**data:events.append((event,data)))
    with pytest.raises(RuntimeError,match='/apply_planning_scene.*timed out'):
        PickMixin.pick_service(n,client,object())
    assert removed==[future] and future.cancelled()
    assert events[-1][1]['service']=='/apply_planning_scene'
