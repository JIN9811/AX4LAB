import copy
import pytest
from rebot_vr_mock.workcell_live import robot_snapshot, SerialReader


def sample():
    return dict(timestamp=100.,controller_running=True,side_schema='operator_left_right_v2',
        raw={'left':[.1,.2,.3,.4,.5,.6,2.5],'right':[-.1,-.2,-.3,-.4,-.5,-.6,5.]},feedback_errors={})


def test_measured_joints_and_gripper_use_existing_coordinates():
    result=robot_snapshot(sample(),now=100.1)
    assert result['arms']['left']['state']=='connected'
    assert result['arms']['left']['joints']['left_joint2']==.2
    assert result['arms']['left']['joints']['left_gripper_joint1']==.025
    assert result['arms']['right']['joints']['right_gripper_joint2']==.05


@pytest.mark.parametrize('change',[
    {'timestamp':98.}, {'timestamp':101.}, {'controller_running':False},
    {'side_schema':'unknown'}, {'timestamp':float('nan')},
])
def test_stale_stopped_future_unknown_data_cannot_drive(change):
    value=sample();value.update(change)
    assert all(a['joints']=={} for a in robot_snapshot(value,now=100.1)['arms'].values())


def test_invalid_or_failed_arm_does_not_hide_other_arm():
    value=sample();value['raw']['left'][2]=float('nan')
    r=robot_snapshot(value,now=100.1)
    assert r['arms']['left']['joints']=={}
    assert r['arms']['right']['state']=='connected'
    value=sample();value['feedback_errors']={'right':'read failed'}
    r=robot_snapshot(value,now=100.1)
    assert r['arms']['left']['state']=='connected'
    assert r['arms']['right']['joints']=={}


def test_missing_status_returns_home_without_fabricated_measurements():
    assert all(a['state']=='disconnected' and a['joints']=={} for a in robot_snapshot(None)['arms'].values())


def test_serial_uses_only_existing_qm_get_routes():
    calls=[]
    def get(path):
        calls.append(path)
        if path=='/api/serial/profiles':
            return {'profiles':[{'id':'qm','module_id':'qm_indicator','name':'QM'}, {'id':'scale','module_id':'cas_mwii_plus','name':'Scale'}]}
        return {'state':'connected','stale':False,'age_s':.1,'measurement':{'valid':True,'checksum_valid':True,'values':{'disp1':677.8},'units':{'disp1':'mm'}}}
    r=SerialReader('http://127.0.0.1:7861',get_json=get)
    assert r.profiles()==[{'id':'qm','name':'QM'}]
    assert r.latest('qm')['measurement']['values']['disp1']==677.8
    with pytest.raises(ValueError):r.latest('scale')
    assert all(path.endswith('/profiles') or path.endswith('/qm/latest') for path in calls)


@pytest.mark.parametrize('url',['http://example.com','http://127.0.0.1:7861/private','https://user:secret@localhost','http://127.0.0.1:7861?x=1'])
def test_serial_destination_is_explicit_loopback_origin(url):
    with pytest.raises(ValueError):SerialReader(url)


def test_browser_articulation_matches_urdf_forward_kinematics(tmp_path):
    import json, subprocess, sys
    from pathlib import Path
    import numpy as np
    from scipy.spatial.transform import Rotation
    root=Path(__file__).resolve().parents[1]
    sys.path.insert(0,str(root/'tools'))
    from export_workcell_preview import scene_data
    model=scene_data()['robot']
    poses=[model['home'],{**model['home'],'left_joint2':.4,'left_joint3':-.8,'right_joint1':-.7,'right_joint4':.3,'left_gripper_joint1':.025,'left_gripper_joint2':.025}]
    payload=tmp_path/'input.json';payload.write_text(json.dumps({'model':model,'poses':poses}))
    three=(root/'src/rebot_vr_mock/web/workcell/vendor/three.module.js').as_uri()
    module=(root/'src/rebot_vr_mock/web/workcell/robot-view.mjs').as_uri()
    code=f"""import * as T from {json.dumps(three)};
import {{createRobot}} from {json.dumps(module)};
import fs from 'node:fs';
const data=JSON.parse(fs.readFileSync(process.argv[1]));
const robot=createRobot(T,new T.Scene(),data.model);
console.log(JSON.stringify(data.poses.map(p=>{{robot.setPose(p);return Object.fromEntries(Object.entries(robot.links).map(([n,l])=>[n,l.matrixWorld.elements.slice()]));}})));
"""
    worlds=json.loads(subprocess.check_output(['node','--input-type=module','-e',code,str(payload)],text=True))
    for q,actual in zip(poses,worlds):
        expected={'world':np.eye(4)};pending=list(model['joints'])
        while pending:
            progressed=False
            for j in pending[:]:
                if j['parent'] not in expected:continue
                local=np.array(j['transform']).reshape(4,4).T
                motion=np.eye(4);axis=np.array(j['axis'])
                if j['type']=='prismatic':motion[:3,3]=axis*q[j['name']]
                elif j['type'] in ('revolute','continuous'):motion[:3,:3]=Rotation.from_rotvec(axis*q[j['name']]).as_matrix()
                expected[j['child']]=expected[j['parent']]@local@motion
                pending.remove(j);progressed=True
            assert progressed
        for name,tf in expected.items():assert np.allclose(np.array(actual[name]).reshape(4,4).T,tf,atol=1e-9),name


def test_http_reader_rejects_commands_and_cross_origin(tmp_path):
    import importlib.util, json, threading
    from pathlib import Path
    from functools import partial
    from urllib.request import Request,urlopen
    from urllib.error import HTTPError
    from http.server import ThreadingHTTPServer
    path=Path(__file__).resolve().parents[1]/'tools/workcell_preview.py'
    spec=importlib.util.spec_from_file_location('workcell_preview_test',path)
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    status=tmp_path/'status.json';status.write_text(json.dumps(sample()))
    server=ThreadingHTTPServer(('127.0.0.1',0),partial(mod.Handler,assets=tmp_path,status=status,serial=None))
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    base=f'http://127.0.0.1:{server.server_port}'
    try:
        with urlopen(base+'/api/robot') as r:assert json.load(r)['arms']['left']['state']=='disconnected'
        for method in ('POST','PUT','DELETE'):
            with pytest.raises(HTTPError) as e:urlopen(Request(base+'/api/robot',method=method))
            assert e.value.code==(404 if method=='POST' else 501)
        with pytest.raises(HTTPError) as e:urlopen(Request(base+'/api/robot',headers={'Origin':'https://other.invalid'}))
        assert e.value.code==403
        with pytest.raises(HTTPError) as e:urlopen(base+'/status.json')
        assert e.value.code==404
    finally:server.shutdown();server.server_close();thread.join()


def test_export_updates_owned_symlinks_but_preserves_user_directories(tmp_path):
    import sys
    from pathlib import Path
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
    from export_workcell_preview import link_asset
    old=tmp_path/'old';new=tmp_path/'new';old.mkdir();new.mkdir()
    dest=tmp_path/'textures';dest.symlink_to(old,target_is_directory=True)
    link_asset(dest,new)
    assert dest.resolve()==new
    owned=tmp_path/'user';owned.mkdir();(owned/'keep').write_text('keep')
    with pytest.raises(FileExistsError):link_asset(owned,new)
    assert (owned/'keep').read_text()=='keep'
