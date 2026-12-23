import copy
from types import SimpleNamespace as NS
import pytest
import numpy as np
from reorient_task import ReorientTask


def test_held_route_never_resets_or_repicks_and_tries_two_transfers():
    calls=[];state={'holder':'right','q':.37,'stages':[]}
    def snapshot():return copy.deepcopy(state)
    def restore(s):state.clear();state.update(copy.deepcopy(s))
    def direct(face,point):calls.append(('direct',state['holder']));return None
    def transfer_place(face,point):
        calls.append(('transfer_place',state['holder']))
        if state['holder']=='left':state['stages'].append('final');return {'success':True}
    def transfer(candidate):
        calls.append(('transfer',candidate));state['holder']='left';state['stages'].append('transfer')
    n=NS(snapshot=snapshot,restore=restore,try_place=direct,try_transfer_place=transfer_place,
         handover_candidates=lambda face,limit:[{'face':face}],handover=transfer,
         event=lambda *a,**k:None)
    result=ReorientTask.plan_held(n,3,[.46,-.26,0])
    assert result=={'success':True}
    assert calls[:2]==[('direct','right'),('transfer_place','right')]
    assert state['q']==.37 and state['stages']==['transfer','final']


def test_failed_held_route_restores_original_attachment_and_joints():
    state={'holder':'left','q':[.13],'stages':[]};initial=copy.deepcopy(state)
    def restore(s):state.clear();state.update(copy.deepcopy(s))
    def fail(*a):state['q']=[.9];return None
    n=NS(snapshot=lambda:copy.deepcopy(state),restore=restore,try_place=fail,try_transfer_place=fail,
         handover_candidates=lambda *a,**k:[],event=lambda *a,**k:None)
    with pytest.raises(RuntimeError,match='complete'):ReorientTask.plan_held(n,6,[.45,0,0])
    assert state==initial
