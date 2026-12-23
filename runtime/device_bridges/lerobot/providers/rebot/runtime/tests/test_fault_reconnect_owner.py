import json
from types import SimpleNamespace as NS
from concurrent.futures import ThreadPoolExecutor
import pytest
from test_no_bulk_release import sink,rclpy,Reader,Status,tick


def test_inherited_fault_cannot_arm_or_replay(monkeypatch,tmp_path):
    readers={k:Reader() for k in sink.SIDES}
    for k,r in readers.items():
        r.pool=ThreadPoolExecutor(max_workers=7)
        r.close=r.pool.shutdown
        r.side=k
    monkeypatch.setattr(sink,'resolve_channels',lambda _:dict(left='left',right='right'))
    monkeypatch.setattr(sink,'Reader',lambda ch,*args:readers[ch])
    monkeypatch.setattr(sink,'RSStatus',lambda ch:Status())
    f=tmp_path/'motor-control-state.json'
    old=dict(fault="retained",side_schema=sink.SIDE_SCHEMA,released_sides=[],
             side_errors=dict(left="lost",right="lost"),
             motor_recovery=dict(incident=None,attempted=[],status=dict(busy=False,phase="IDLE")))
    f.write_text(json.dumps(old))
    args=NS(drive=True,manual_enable=True,status_file=None,state_file=str(f),
        reconnect_fault='retained',startup_reset_if_off=False,preserve_planning_support=True,command=None)
    rclpy.init()
    try:
        n=sink.MotorSink(args)
        try:
            for i in range(4):tick(n)
            assert n.hold_requested and n.fault=="retained" and not n.sessions and len(n.raw)==2
            assert not n.manual_torque("both",NS(data=True),NS()).success
            assert not n.recovery_start(NS(),NS()).success
            assert not any(m.calls for r in readers.values() for m in r.motors)
        finally:
            n.close()
            n.destroy_node()
        assert json.loads(f.read_text())==old
    finally:
        rclpy.shutdown()


def test_interrupted_writer_recovered_by_new_feedback_owner(monkeypatch,tmp_path):
    """Use the real owner lifecycle with fake readers on an isolated ROS domain."""
    readers={}
    def new_reader(side,*args):
        r=readers[side]=Reader()
        r.pool=ThreadPoolExecutor(max_workers=7)
        r.close=r.pool.shutdown
        r.side=side
        r.motors[6].robstride_get_param_f32_host_id=lambda *a:0.
        return r
    monkeypatch.setattr(sink,'resolve_channels',lambda _:dict(left='left',right='right'))
    monkeypatch.setattr(sink,'Reader',new_reader)
    monkeypatch.setattr(sink,'RSStatus',lambda ch:Status())
    f=tmp_path/'motor-control-state.json'
    args=NS(drive=True,manual_enable=True,status_file=None,state_file=str(f),
            startup_reset_if_off=False,preserve_planning_support=True,command=None)
    rclpy.init()
    try:
        first=sink.MotorSink(args)
        try:
            assert first.manual_torque('both',NS(data=True),NS()).success
            tick(first)
            target=list(first.sessions['right'].ack_target)
            assert first.fault_writer.close()
            def lost():
                raise OSError('CAN disconnected')
            for r in readers.values():r.read=lost
            tick(first)
            original=json.loads(f.read_bytes())
            assert original['motor_recovery']==first.recovery.persistent()
            assert original['motor_recovery']['status']['phase']=='IDLE'
            assert original['interrupted_hold']['samples']['right']['ack_target']==target
            assert not any(c[0]=='disable' for r in readers.values() for m in r.motors for c in m.calls)
        finally:
            first.close()
            first.destroy_node()
        assert not (tmp_path/'motor-fault-archive').exists()
        args.reconnect_fault=original['fault']
        second=sink.MotorSink(args)
        try:
            tick(second)
            assert second.fault==original['fault'] and second.hold_requested
            assert not second.sessions and not second.resume_targets
            assert not any(m.calls for r in readers.values() for m in r.motors)
        finally:
            second.close()
            second.destroy_node()
        archive,=(tmp_path/'motor-fault-archive').glob('*.json')
        assert json.loads(archive.read_bytes())==original['interrupted_hold']
        assert json.loads((tmp_path/'motor-hold-targets.json').read_bytes())['arms']=={}
    finally:
        rclpy.shutdown()
