import json
import socket
import threading
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from rebot_tasks import vla
from rebot_tasks.model import DEFAULTS, InvalidTask, from_xml, to_xml
from rebot_tasks.runs import RunController
from rebot_tasks.store import Conflict, TaskStore

PROMPT = 'Move {blue} <cube> & stop\n테스트'
MODEL = 'policy/model.safetensors'


def tree(op):
    params = dict(DEFAULTS['VLA'], model=MODEL, operation=op, task_instruction=PROMPT)
    root = dict(id='node', type='VLA', label='VLA', children=[], params=params)
    return dict(schema_version=1, id='demo', name='demo', root=root, layout={})


@pytest.mark.parametrize('op', ['load', 'play', 'load_play', 'unload'])
def test_roundtrip(op):
    task = tree(op)
    assert from_xml(to_xml(task))['root'] == task['root']


@pytest.mark.parametrize('bad', [dict(operation='shell'), dict(model=''), dict(target='../'),
                                 dict(duration_s=-1), dict(task_instruction='  '), dict(command='x')])
def test_invalid(bad):
    task = tree('load_play')
    task['root']['params'].update(bad)
    with pytest.raises(InvalidTask):
        to_xml(task)


class Adapter:
    task = PROMPT
    def __init__(self):
        self.actions = []
        self.end = threading.Event()

    def load(self, target, model):
        self.actions.append(('load', target, model))

    def play(self, text, duration, stop, ready):
        self.task = text
        self.actions.append('play')
        ready(self)
        for _ in range(300):
            if self.end.is_set() or stop.wait(.01):
                self.actions.append('cancel' if stop.is_set() else 'end')
                return
        raise RuntimeError('no control received')

    def text_input_error(self, text, *, instruction):
        return 'rejected' if text == 'reject' else None

    def set_task(self, value):
        self.task = value
        return True

    def unload(self):
        self.actions.append('unload')


@contextmanager
def worker(folder, adapter):
    with vla.Server(folder, adapter) as server:
        thread = threading.Thread(target=server.serve_forever, args=(.01,))
        thread.start()
        try:
            yield
        finally:
            server.shutdown()
            thread.join()


def test_reuse_update_cancel_and_revision(tmp_path):
    adapter = Adapter()
    store = TaskStore(tmp_path)
    saved = store.save('demo', tree('play'), None)
    runs = RunController(store, SimpleNamespace())
    run = runs.runs['run'] = dict(id='run', status='RUNNING', mode='planning', events=[], node_states={})
    runs.active = 'run'
    def packet(op, **params):
        return dict(command='execute', run_id='run', node_id='node',
                    params={**tree(op)['root']['params'], **params})
    with worker(tmp_path, adapter):
        with pytest.raises(ValueError, match='Load'):
            vla.request(tmp_path, packet('play'))
        vla.request(tmp_path, packet('load'))
        with pytest.raises(ValueError, match='Load'):
            vla.request(tmp_path, packet('play', model='wrong.safetensors'))
        for op in ('play', 'load_play'):
            with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as channel, vla.socket_path(tmp_path) as path:
                channel.settimeout(4)
                channel.connect(path)
                vla.send(channel, packet(op))
                event = channel.recv(32768).decode()
                runs._event('run', dict(event='vla', status='RUNNING', node_id='node', message=event))
                if op == 'load_play':
                    with pytest.raises(Conflict):
                        runs.change_instruction('run', update)
                update = dict(run['vla'], task_instruction='place it')
                with pytest.raises(Conflict):
                    runs.change_instruction('run', dict(update, task_instruction='reject'))
                assert run['vla']['task_instruction'] == PROMPT
                assert runs.change_instruction('run', update)['task_instruction'] == adapter.task == 'place it'
                assert store.get('demo') == saved
                if op == 'play':
                    channel.shutdown(socket.SHUT_WR)
                else:
                    adapter.end.set()
                assert json.loads(channel.recv(32768))['state'] == 'done'
                runs._event('run', dict(event='node', status='SUCCESS', node_id='node'))
                assert 'vla' not in run
        vla.request(tmp_path, packet('unload'))
        assert adapter.actions == [('load','local',MODEL),'play','cancel','play','end','unload']
