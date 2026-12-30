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


def test_scene_retry_uses_independent_live_reader_and_drops_late_python_replies():
    import threading
    from moveit_msgs.msg import PlanningScene
    from moveit_msgs.srv import GetPlanningScene
    calls, removed, diagnostics = [], [], []
    def pending(req):
        calls.append(Future())
        return calls[-1]
    def timeout(*_):
        raise RuntimeError('ROS request timed out')
    def scene(canceled, *, idle_only):
        assert idle_only and not canceled()
        assert all(x.cancelled() for x in calls)
        return PlanningScene(name='new workcell')
    client=NS(srv_name='/get_planning_scene',wait_for_service=lambda **_:True,
              call_async=pending,remove_pending_request=removed.append)
    n=NS(pick_scene=client, pick_planner=NS(scene=scene), stop_event=threading.Event(),
         await_future=timeout,log=lambda event,**data:diagnostics.append(event))
    result=PickMixin.pick_service(n,client,GetPlanningScene.Request())
    assert result.scene.name=='new workcell'
    assert len(removed)==2 and removed==calls and diagnostics[-1]=='ROS_SCENE_NATIVE_RECOVERED'


def test_recent_scene_failover_shortens_only_read_probes_until_primary_recovers():
    import threading
    import time
    from moveit_msgs.srv import GetPlanningScene
    waits=[]
    def wait(future,timeout):
        waits.append(timeout)
        if len(waits)<=2:
            raise RuntimeError('ROS request timed out')
        future.set_result('live')
        return future.result()
    client=NS(srv_name='/get_planning_scene',wait_for_service=lambda **_:True,
              call_async=lambda req:Future(), remove_pending_request=lambda f:None)
    n=NS(pick_scene=client,pick_planner=NS(scene=lambda *a,**k:None),
         stop_event=threading.Event(),_scene_read_recovery_until=time.monotonic()+60,
         await_future=wait,log=lambda *a,**k:None)
    for _ in range(2):
        assert PickMixin.pick_service(n,client,GetPlanningScene.Request())=='live'
    assert waits==pytest.approx([.3,.7,15.,1.],abs=.1)


def test_snapshot_recovery_skips_a_busy_or_absent_planner():
    from pick_planner_worker import PickPlannerWorker
    worker=PickPlannerWorker(lambda *args, **kwargs: None)
    assert worker.scene(idle_only=True) is None
    with worker.lock:
        assert worker.scene(idle_only=True) is None


def test_concurrent_scene_failovers_each_receive_a_fresh_snapshot():
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from moveit_msgs.msg import PlanningScene
    from moveit_msgs.srv import GetPlanningScene

    entered, second_probe = threading.Event(), threading.Event()
    reads = []
    def snapshot(canceled, *, idle_only):
        assert idle_only and not canceled()
        reads.append(len(reads)+1)
        current = len(reads)
        entered.set()
        assert second_probe.wait(2)
        assert len(reads) == current
        return PlanningScene(name=str(current))
    def timeout(*_):
        if entered.is_set():
            second_probe.set()
        raise RuntimeError('ROS request timed out')
    client=NS(srv_name='/get_planning_scene',wait_for_service=lambda **_:True,
              call_async=lambda req:Future(), remove_pending_request=lambda f:None)
    n=NS(pick_scene=client, pick_planner=NS(scene=snapshot), stop_event=threading.Event(),
         _scene_fallback_lock=threading.Lock(), await_future=timeout, log=lambda *a,**k: None)
    with ThreadPoolExecutor(max_workers=2) as pool:
        primary=pool.submit(PickMixin.pick_service,n,client,GetPlanningScene.Request())
        assert entered.wait(2)
        secondary=pool.submit(PickMixin.pick_service,n,client,GetPlanningScene.Request())
        assert [primary.result().scene.name,secondary.result().scene.name] == ['1','2']
