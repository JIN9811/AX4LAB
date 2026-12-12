from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace as NS
import threading

import pytest

from grasp_model_pool import ModelPool
from grasp_stl_selection import GraspStlSelection, Conflict


def fixture_mesh(n):
    return f"""solid mesh
facet normal 0 0 1
outer loop
vertex 0 0 0
vertex {n} 0 0
vertex 0 {n} {n}
endloop
endfacet
endsolid mesh
""".encode()


class SearchFixture(GraspStlSelection):
    def __init__(self, path):
        self.lock = threading.RLock()
        self.busy = self.recovery_required = False
        self.model_change = self.route_cleanup_token = self.route_lease_token = None
        self.pick_scene = NS(service_is_ready=lambda:False)
        self.attached_visual = self.held_cad = None
        self.mtc_run_id = 'old'
        self.candidates = ['old geometry']
        base = path/'default.json'
        mesh = fixture_mesh(20)
        (path/'initial.stl').write_bytes(mesh)
        base.write_text(json.dumps(dict(mesh='initial.stl', mesh_sha256=hashlib.sha256(mesh).hexdigest(),
                                        mesh_scale_to_m=.001, iterations=3)))
        self.a = NS(stl_library=path/'library', output=path/'search', foundation_config=base)
        self.init_stl_library(self.a)
        self.models = ModelPool('yolo_foundationpose', {'yolo':[], 'foundationpose':['fake','--config',str(self.a.foundation_config)]}, path/'worker.log')

    def clear_candidates(self):
        self.candidates = []


def test_switch_unloaded_pins_next_load_and_survives_restart(tmp_path):
    node = SearchFixture(tmp_path)
    old = node.active_stl
    new = node.stls.add('part.stl', fixture_mesh(28), .001)
    assert node.stls.list()['active_id'] == old['id']
    assert node.apply_stl(new['id']) == dict(active_id=new['id'], item=new)
    cfg = json.loads(node.a.foundation_config.read_text())
    assert cfg['mesh_sha256'] == new['sha256'] and cfg['iterations'] == 3
    assert Path(cfg['mesh']).read_bytes() == fixture_mesh(28)
    assert node.models.commands['foundationpose'][-1] == str(node.a.foundation_config)
    assert node.models.status()['state'] == 'unloaded'
    assert node.mtc_run_id is None and node.candidates == []
    restarted = SearchFixture(tmp_path)
    assert restarted.active_stl == new and restarted.a.foundation_config == node.a.foundation_config


def test_failed_swap_keeps_cached_candidates_and_current_mesh(tmp_path):
    node = SearchFixture(tmp_path)
    before = node.a.foundation_config
    new = node.stls.add('part.stl', fixture_mesh(28), .001)
    @contextmanager
    def fail(_):
        raise RuntimeError('test CUDA preparation failed')
        yield
    node.models.prepare_foundation_config = fail
    with pytest.raises(RuntimeError, match='preparation failed'):
        node.apply_stl(new['id'])
    assert node.stls.list()['active_id'] == node.active_stl['id'] != new['id']
    assert node.mtc_run_id == 'old' and node.a.foundation_config == before
    assert node.model_change is None and not node.busy


def test_busy_or_attached_cannot_change_selection(tmp_path):
    node = SearchFixture(tmp_path)
    new = node.stls.add('part.stl', fixture_mesh(28), .001)
    node.busy = True
    with pytest.raises(Conflict):
        node.apply_stl(new['id'])
    node.busy = False
    node.held_cad = object()
    with pytest.raises(Conflict):
        node.apply_stl(new['id'])
    assert node.stls.list()['active_id'] == node.active_stl['id'] != new['id']


def test_failed_manifest_commit_preserves_live_worker(tmp_path, monkeypatch):
    import grasp_model_pool
    node = SearchFixture(tmp_path)
    new = node.stls.add('part.stl', fixture_mesh(28), .001)
    closed = []
    old_worker = NS(process=NS(poll=lambda:None),close=lambda:closed.append('old'))
    old_cmd = node.models.commands['foundationpose']
    node.models.workers['foundationpose'] = old_worker
    monkeypatch.setattr(grasp_model_pool, 'Worker', lambda *args:NS(
        reply=lambda *args:None, close=lambda:closed.append('prepared')))
    def fail(*args):
        raise OSError('manifest write failed')
    monkeypatch.setattr('rebot_tasks.stl_library.atomic_json', fail)
    with pytest.raises(OSError, match='manifest write failed'):
        node.apply_stl(new['id'])
    assert closed == ['prepared']
    assert node.models.commands['foundationpose'] == old_cmd
    assert node.models.workers['foundationpose'] is old_worker
    assert node.stls.list()['active_id'] == node.active_stl['id'] != new['id']
