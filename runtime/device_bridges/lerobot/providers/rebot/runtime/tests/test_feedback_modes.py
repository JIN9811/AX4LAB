"""Use fake motors with no transport. Verify service semantics on an inhibited owner."""
import json
import time
from types import SimpleNamespace as NS
import pytest
from test_no_bulk_release import sink, node

class Replies:
    def __init__(self,side,bad):
        self.side=side
        self.bad=bad
    def __call__(self,ids,since,mode,allow_fault):
        assert mode is None and allow_fault is True
        mid,=ids
        if self.bad=='timeout' and mid==3:
            raise TimeoutError('missing')
        self.reply=dict(motor_id=mid,mode=0 if self.side=='left' else 2,received=time.time(),flags=int(mid==6))
        return {mid:self.reply['mode']}
    def latest(self,mid):
        if self.bad=='old':self.reply['received']-=3
        if self.bad=='wrong':self.reply['motor_id']=42
        if self.bad=='missing':return None
        return self.reply
    def close(self):pass

@pytest.mark.parametrize("change",['ok','timeout','old','wrong','missing','active','driving','healthy','tracking','disabled','exit','wrong_owner','lease'])
def test_no_control_or_reset_in_observation(node, change):
    n=node
    n.args.reconnect_fault=n.fault='retained'
    n.manual_enable=n.hold_requested=n.preserve_planning_support=True
    events=[]
    for side,reader in n.readers.items():
        n.status_readers[side]=Replies(side,change)
        for mid,motor in enumerate(reader.motors,1):
            motor.robstride_set_active_report=lambda enabled,mid=mid,side=side:events.append((side,mid,enabled))
    if change=='active':n.sessions['left']=NS()
    if change=='driving':n.grippers['right']=NS()
    if change=='healthy':n.fault=''
    if change=='tracking':n.tracking['left']=True
    if change=='disabled':n.manual_enable=False
    if change=='exit':n.exit_requested=True
    if change=='wrong_owner':n.args.reconnect_fault='other'
    if change=='lease':n.lease.allowed['right']=True
    try:
        response=n.feedback_modes(NS(),NS())
        assert response.success==(change=='ok')
        if response.success:
            obs=json.loads(response.message)
            assert obs['diagnostic_only'] and len(events)==28
            for side in ('left','right'):
                assert [r['mode'] for r in obs['arms'][side]]==[0 if side=='left' else 2]*7
                assert obs['arms'][side][5]['flags']==1
        else:
            assert not n.mode_observation
        if change not in {'ok','timeout','old','wrong','missing'}:
            assert not events
        assert all(a[:2]==b[:2] and a[2] and not b[2] for a,b in zip(events[::2],events[1::2],strict=True))
        assert not any(m.calls for r in n.readers.values() for m in r.motors)
        assert not n.startup_reset_result
    finally:
        n.sessions.clear()
        n.grippers.clear()

def test_inhibited_node_exports_only_manually_requested_sample(monkeypatch,tmp_path):
    from test_no_bulk_release import Reader, tick, rclpy
    from concurrent.futures import ThreadPoolExecutor
    motors={side:Reader() for side in sink.SIDES}
    for side,r in motors.items():
        r.pool=ThreadPoolExecutor(max_workers=7)
        r.close=r.pool.shutdown
        r.side=side
    monkeypatch.setattr(sink,'resolve_channels',lambda _:dict(left='left',right='right'))
    monkeypatch.setattr(sink,'Reader',lambda ch,*args:motors[ch])
    monkeypatch.setattr(sink,'RSStatus',lambda ch:Replies(ch,"ok"))
    f=tmp_path/'motor-control-state.json'
    old=dict(fault="retained",side_schema=sink.SIDE_SCHEMA,released_sides=[],
             side_errors=dict(left="lost",right="lost"),
             motor_recovery=dict(incident=None,attempted=[],status=dict(busy=False,phase="IDLE")))
    f.write_text(json.dumps(old))
    args=NS(drive=True,manual_enable=True,status_file=str(tmp_path/'status.json'),state_file=str(f),
        reconnect_fault='retained',startup_reset_if_off=False,preserve_planning_support=True,command=None)
    rclpy.init()
    try:
        n=sink.MotorSink(args)
        try:
            assert not n.mode_observation and n.mode_observer_available()
            assert '/hardware/feedback_modes' in {s.srv_name for s in n.services}
            for i in range(2):tick(n)
            packet=n.feedback_modes(NS(),NS())
            assert packet.success and json.loads(packet.message)==n.mode_observation
            saved=[]
            monkeypatch.setattr(n.telemetry,'submit',lambda key,fn:fn() if key=='status' else None)
            monkeypatch.setattr(n,'deliver_status',lambda p:saved.append(json.loads(p)))
            n.report()
            assert saved[-1]['last_mode_observation']==n.mode_observation
            assert not saved[-1]['enabled'] and not saved[-1]['last_submitted_arm_rad']
            assert n.fault=='retained' and n.hold_requested and n.mode_observer_available()
            assert not any(m.calls for r in motors.values() for m in r.motors)
        finally:
            n.request_exit()
            n.close()
            n.destroy_node()
    finally:rclpy.shutdown()


def test_planning_client_uses_dedicated_read_service(monkeypatch,capsys):
    import sys
    import planning_ros as ros
    called=[]
    def connect(kind,name):
        called.append((kind,name))
        return NS(wait_for_service=lambda **kw: True,call_async=lambda req:NS(done=lambda: True,
                  result=lambda:NS(success=True,message='{}')))
    monkeypatch.setattr(ros.rclpy,'create_node',lambda name:NS(create_client=connect,destroy_node=lambda:None))
    monkeypatch.setattr(ros.rclpy,'spin_until_future_complete',lambda *a,**kw:None)
    monkeypatch.setattr(sys,'argv',['planning_ros.py','feedback-modes'])
    ros.main()
    assert called==[(ros.Trigger,'/hardware/feedback_modes')]
    assert json.loads(capsys.readouterr().out)['success']


def test_observer_uses_existing_type2_reports_without_new_transactions(node):
    import socket
    import struct
    from rebot_vr_mock.rs_status import RSStatus

    n = node
    n.args.reconnect_fault = n.fault = "retained"
    n.manual_enable = n.hold_requested = n.preserve_planning_support = True
    events = []
    reads = []

    def fake_bank(side):
        motor_ids = iter(range(1, 8))
        def receive(*_):
            mid = next(motor_ids)
            reads.append((side, mid))
            cid = (2 << 24) | (2 << 22) | (mid << 8) | 0xfd
            stamp = time.time_ns()
            speed = 0xfffe if side == "left" else 0
            payload = struct.pack(">HHHH", 1234, speed, 0x7fff, 321)
            frame = struct.pack("=IB3x8s", cid, 8, payload)
            anc = [(socket.SOL_SOCKET, 35, struct.pack("=qq", *divmod(stamp, 10**9)))]
            return frame, anc, 0, None
        bank = object.__new__(RSStatus)
        bank.channel = side
        bank.bus = NS(recvmsg=receive, gettimeout=lambda: .08, settimeout=lambda _: None, close=lambda: None)
        return bank

    for side, reader in n.readers.items():
        n.status_readers[side] = fake_bank(side)
        for mid, motor in enumerate(reader.motors, 1):
            motor.robstride_set_active_report = lambda flag, s=side, m=mid: events.append((s,m,flag))
    response = n.feedback_modes(NS(), NS())
    assert response.success, response.message
    result = json.loads(response.message)
    assert result["diagnostic_only"] and result == n.mode_observation
    assert reads == [(side, mid) for side in sink.SIDES for mid in range(1, 8)]
    assert events == [(s, mid, flag) for s, mid in reads for flag in (True, False)]
    assert not any(m.calls for r in n.readers.values() for m in r.motors)
    for side, bank in result["arms"].items():
        for row in bank:
            proximal = row["id"] <= 3
            assert row["motor_model"] == ("rs-06" if proximal else "rs-00")
            assert row["speed_rad_s"] == (50. if proximal else 33.) * (1 if side=="left" else -1)
            assert row["torque_nm"] == 0.
            assert row["mode"] == 2 and not row["flags"]
