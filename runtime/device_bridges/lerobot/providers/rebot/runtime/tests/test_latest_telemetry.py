import threading


def test_latest_replaces_pending_values_without_blocking_producer():
    from rebot_vr_mock.latest_telemetry import LatestTelemetry
    worker=LatestTelemetry();entered=threading.Event();release=threading.Event();last=threading.Event();seen=[]
    def block():entered.set();release.wait(1)
    try:
        worker.submit('state',block);assert entered.wait(.2)
        assert worker.snapshot()['active']=='state'
        for value in range(100):
            worker.submit('state',lambda v=value:(seen.append(v),last.set()))
        assert worker.snapshot()['pending']==1
        release.set();assert last.wait(.5)
        assert seen==[99]
    finally:release.set();assert worker.close()
    assert worker.submit('state',lambda:None) is False


def test_callback_error_does_not_kill_telemetry_worker():
    from rebot_vr_mock.latest_telemetry import LatestTelemetry
    worker=LatestTelemetry();done=threading.Event()
    def fail():raise RuntimeError('transport blocked')
    try:
        worker.submit('bad',fail);worker.submit('good',done.set)
        assert done.wait(.5)
        assert worker.snapshot()['errors']==1
    finally:assert worker.close()
