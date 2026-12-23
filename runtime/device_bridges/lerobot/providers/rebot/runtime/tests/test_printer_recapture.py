from types import SimpleNamespace as NS
import json
import threading
import time
import pytest
pytest.importorskip('moveit_msgs')
import mtc_printer_pick as pick

@pytest.mark.parametrize('side', ['left','right'])
@pytest.mark.parametrize('noise,expected', [([.002],1),([.01,.002],2),([.01,.009,.002],3),([.012,.011,.010],3)])
def test_recapture_in_place(monkeypatch, tmp_path, side, noise, expected):
    folder=tmp_path / ('printer-specimen-'+side)
    joints={side+'_joint1':1.}
    captures=[]
    def capture(node,arm,path):
        assert path==folder and arm==side
        path.mkdir()
        captures.append(time.time())
        (path/'rgbd.npz').write_text(str(len(captures)))
        return dict(time=time.time(),joints=joints,serial='cam',frame_received_time=len(captures))
    def register(path, layout, measurement, printer):
        assert path==folder and printer=='printer_'+side and measurement is None
        return {'entrance_registration': {'edge_spread_m':noise[len(captures)-1]}},None,None
    monkeypatch.setattr(pick,'register_observation',register)
    monkeypatch.setattr(pick,'capture_frame',capture)
    node=NS(state=lambda *_: ({},joints),stop_event=threading.Event())
    view=NS(require_current_surface=lambda:None)
    result=pick.refresh_printer_frame(node,side,folder,capture(node,side,folder),view,{},'printer_'+side)
    assert len(captures)==result['frame_received_time']==expected
    assert (folder/'rgbd.npz').read_text()==str(expected)
    for i in range(1,expected):
        assert (tmp_path/f'{folder.name}-rejected-{i}'/'rgbd.npz').read_text()==str(i)
    if expected>1:
        assert len(json.loads((tmp_path/(folder.name+'-captures.json')).read_text()))==expected

@pytest.mark.parametrize('error', ['stop','stale','camera','moved'])
def test_no_replay_after_stop_stale_camera_or_motion(tmp_path,monkeypatch,error):
    folder=tmp_path/'printer-specimen-left'
    folder.mkdir()
    first=dict(serial='L',joints={'left_joint1':0.},time=time.time(),frame_received_time=1)
    node=NS(stop_event=threading.Event(),state=lambda *_:({},first['joints']))
    def register(*_):
        if error=='stop':
            node.stop_event.set()
        return dict(entrance_registration={'edge_spread_m':.010}),None,None
    def capture(*_):
        if error=='stop':
            pytest.fail('captured after cancellation')
        if error=='moved':
            node.state=lambda *_: ({},{'left_joint1':.3})
        return dict(first,serial='R' if error=='camera' else 'L',frame_received_time=1 if error=='stale' else 2)
    monkeypatch.setattr(pick,'register_observation',register)
    monkeypatch.setattr(pick,'capture_frame',capture)
    with pytest.raises((ValueError,RuntimeError), match='canceled|newer frame|arm moved'):
        pick.refresh_printer_frame(node,'left',folder,first,NS(require_current_surface=lambda:None),{},'printer_left')
