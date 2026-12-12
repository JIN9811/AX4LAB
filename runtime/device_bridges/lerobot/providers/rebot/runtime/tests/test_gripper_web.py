import importlib.util,json,threading
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
import pytest
from rebot_vr_mock.gripper_assets import AssetConfig

@pytest.fixture
def web(tmp_path):
    path=Path(__file__).parents[1]/'tools/workcell_preview.py'
    spec=importlib.util.spec_from_file_location('preview',path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    store=AssetConfig(tmp_path/'grippers.json')
    server=ThreadingHTTPServer(('127.0.0.1',0),partial(m.Handler,assets=tmp_path,status=tmp_path/'status.json',serial=None,grippers=store))
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    yield 'http://127.0.0.1:'+str(server.server_port),store
    server.shutdown();server.server_close();thread.join()

def test_web_selection_shared_with_rviz_store_and_catalog(web):
    base,store=web
    assert json.load(urlopen(base+'/api/grippers'))['catalog']['soft']['left'][0]['mesh'].endswith('mount_left.stl')
    req=Request(base+'/api/grippers',data=json.dumps({'arm':'left','asset':'soft'}).encode(),headers={'Content-Type':'application/json'})
    assert json.load(urlopen(req))['arms']=={'left':'soft','right':'hard'}
    assert store.read()['arms']['left']=='soft'
    store.select('right','soft')
    assert json.load(urlopen(base+'/api/grippers'))['arms']['right']=='soft'

def test_cross_origin_and_invalid_mutations_rejected(web):
    base,store=web
    for headers,data,code in [({'Content-Type':'application/json','Origin':'https://example.com'},b'{}',403),
                              ({'Content-Type':'application/json'},b'{"arm":"left","asset":"invalid"}',400),
                              ({'Content-Type':'text/plain'},b'{}',400)]:
        with pytest.raises(HTTPError) as err:urlopen(Request(base+'/api/grippers',data=data,headers=headers))
        assert err.value.code==code
    assert not store.path.exists()
