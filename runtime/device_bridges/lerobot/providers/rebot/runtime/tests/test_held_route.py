import copy
import pytest
from rebot_vr_mock.held_route import execute_stages,validate_route


def route():
    return {'schema':'rebot.held-route.v1','success':True,'initial_holder':'right','stages':[
        {'kind':'motion','name':'receiver_close','side':'left'},
        {'kind':'ownership','name':'transfer','holder':'left'},
        {'kind':'motion','name':'donor_open','side':'right'},
        {'kind':'motion','name':'place_open','side':'left'},
        {'kind':'ownership','name':'release','holder':None}]}

class Ops:
    def __init__(self,contact=True):self.events=[];self.contact=contact
    def check(self,s):self.events.append('check')
    def close(self,s):self.events.append('close');return self.contact
    def transfer(self,s,remaining):self.events.append('transfer')
    def open(self,s):self.events.append('open:'+s['side'])
    def release(self,s):self.events.append('release')
    def check_release(self,s):self.events.append('check_release')
    def move(self,s):self.events.append('move')


def test_failed_receiver_never_transfers_or_opens_donor():
    ops=Ops(False)
    with pytest.raises(RuntimeError,match='contact'):execute_stages(route(),ops)
    assert ops.events==['check','close']


def test_donor_opens_only_after_confirmed_transfer_and_release_after_check():
    ops=Ops();execute_stages(route(),ops)
    events=[x for x in ops.events if x!='check']
    assert events==['close','transfer','open:right','check_release','open:left','release']


def test_missing_receiver_stage_or_wrong_side_cannot_release_donor():
    for mutate in [lambda r:r['stages'].pop(0),lambda r:r['stages'][1].update(holder='right')]:
        r=route();mutate(r);ops=Ops()
        with pytest.raises(RuntimeError):execute_stages(r,ops)
        assert not any(e.startswith('open') for e in ops.events)


def test_transfer_failure_keeps_donor_closed():
    ops=Ops()
    def fail(*a):raise RuntimeError('remaining route invalid')
    ops.transfer=fail
    with pytest.raises(RuntimeError):execute_stages(route(),ops)
    assert not any(e.startswith('open') for e in ops.events)
