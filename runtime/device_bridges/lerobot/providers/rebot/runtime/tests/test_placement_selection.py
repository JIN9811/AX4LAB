import json
import numpy as np
import pytest


def test_point_and_face_roundtrip_and_legacy_point(tmp_path):
    from rebot_vr_mock.placement_selection import load_target,save_target
    path=tmp_path/'point.json'
    path.write_text('[0.45,0,0]')
    point,face=load_target(path,default_face=5)
    assert face==5
    save_target(path,[.50,.1,.083],2)
    point,face=load_target(path)
    np.testing.assert_array_equal(point,[.50,.1,.083]);assert face==2
    assert json.loads(path.read_text())['up_face']==2


@pytest.mark.parametrize('value',[0,7,True,1.5,'abc','2.0'])
def test_invalid_number_cannot_replace_saved_target(tmp_path,value):
    from rebot_vr_mock.placement_selection import save_target
    path=tmp_path/'point.json';path.write_text('old')
    with pytest.raises(ValueError):save_target(path,[.45,0,0],value)
    assert path.read_text()=='old'


@pytest.mark.parametrize('face,axis,sign',[(1,0,1),(2,0,-1),(3,1,1),(4,1,-1),(5,2,1),(6,2,-1)])
def test_requested_face_overrides_captured_face_and_handles_offset_grasp(face,axis,sign):
    from rebot_vr_mock.point_place import TOUCHDOWN_MARGIN_M,placement_targets,release_check
    relative=np.eye(4);relative[:3,3]=[.02,-.005,.01]
    p=placement_targets(relative,np.eye(4),[.0256]*3,[.45,0,0],up_face=face)
    reached=p['final']@relative
    np.testing.assert_allclose(reached[:3,axis]*sign,[0,0,1],atol=1e-12)
    assert p['face_axis']==axis and p['face_sign']==sign
    assert release_check(p['final'],relative,[.0256]*3,[.45,0,0],axis,sign,contact=True)['minimum_gap_m']==pytest.approx(TOUCHDOWN_MARGIN_M)


def test_dialog_cancel_invalid_input_and_numeric_result(tmp_path):
    from face_input import FaceDialog
    from types import SimpleNamespace as NS
    dialog=FaceDialog(tmp_path)
    for code,text,expected,error in [(1,'',None,False),(0,'99',None,True),(0,'3\n',3,False)]:
        dialog.child=NS(poll=lambda:code,returncode=code,communicate=lambda:(text,''))
        done,face,message=dialog.poll()
        assert done and face==expected and bool(message)==error
        assert dialog.child is None


def test_dialog_shutdown_owns_child_even_if_timer_polls_during_close(tmp_path,monkeypatch):
    import face_input
    from types import SimpleNamespace as NS
    dialog=face_input.FaceDialog(tmp_path);events=[];polling=False
    def poll():
        nonlocal polling
        if not polling:
            polling=True;dialog.poll();return None
        return 0
    dialog.child=NS(pid=123,poll=poll,returncode=0,communicate=lambda:(events.append('reap') or ('5','')))
    monkeypatch.setattr(face_input.os,'killpg',lambda pid,sig:events.append(('terminate',pid)))
    dialog.close()
    assert dialog.child is None
    assert events==[('terminate',123),'reap']
