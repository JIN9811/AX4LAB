"""Local MTC/LeRobot handoff. Only the BT owns the execution channel."""
import json
import os
import select
import socket
import socketserver
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path

from .model import _text, valid_id, validate_vla

MAX_PACKET = 65536


@contextmanager
def socket_path(folder, name='vla.sock'):
    # Host bind paths can exceed the 107-byte sockaddr_un limit.
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        yield f'/proc/self/fd/{fd}/{name}'
    finally:
        os.close(fd)


def send(sock, packet):
    raw = json.dumps(packet, ensure_ascii=False, allow_nan=False).encode()
    if len(raw) >= MAX_PACKET or sock.send(raw) != len(raw):
        raise ValueError('Invalid VLA packet size.')


def request(folder, packet):
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as sock, socket_path(folder) as path:
        sock.settimeout(2)
        sock.connect(path)
        send(sock, packet)
        reply = json.loads(sock.recv(MAX_PACKET))
        if reply.get('state') == 'failed':
            raise ValueError(reply['message'])
        return reply


class Playback:
    """Single model slot; play never substitutes another target or implicitly loads."""
    def __init__(self, adapter):
        self.adapter = adapter
        self.lock = threading.Lock()
        self.control = threading.Lock()
        self.stopping = threading.Event()
        self.loaded = None
        self.current = None

    def update(self, packet):
        instruction = packet['task_instruction']
        _text(instruction, 2000, 'Task Instruction')
        with self.control:
            active = self.current
            if not active or any(active[k] != packet[k] for k in ('run_id', 'node_id', 'play_id')):
                raise ValueError('This VLA playback has ended.')
            engine = active['engine']
            error = engine.text_input_error(instruction, instruction=True)
            if error:
                raise ValueError(error)
            if not engine.set_task(instruction) and engine.task != instruction:
                raise ValueError('VLA did not accept the instruction.')
            return {'state': 'applied', 'task_instruction': instruction}

    def execute(self, packet, sock):
        params = packet['params']
        validate_vla(params)
        scope = {k: valid_id(packet[k]) for k in ('run_id', 'node_id')}
        if not self.lock.acquire(blocking=False):
            raise ValueError('Another VLA operation is active.')
        cancelled = threading.Event()
        finished = threading.Event()

        def watch():
            while not finished.is_set():
                if self.stopping.is_set() or select.select([sock], [], [], .1)[0]:
                    cancelled.set()
                    return

        def playing(engine):
            if cancelled.is_set():
                return
            status = dict(scope, play_id=uuid.uuid4().hex, task_instruction=params['task_instruction'])
            with self.control:
                self.current = dict(status, engine=engine)
                send(sock, dict(status, state='playing'))

        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        try:
            op = params['operation']
            target = params['target']
            model = params['model'].strip()
            if op == 'unload':
                if self.loaded and (self.loaded[0] != target or model and self.loaded[1] != model):
                    raise ValueError('Another VLA model is loaded.')
                if self.loaded:
                    self.adapter.unload()
                    self.loaded = None
                return 'VLA unloaded'
            if op in ('load', 'load_play') and self.loaded != (target, model):
                if self.loaded:
                    self.adapter.unload()
                    self.loaded = None
                self.adapter.load(target, model)
                self.loaded = (target, model)
            if not self.loaded or self.loaded[0] != target or model and self.loaded[1] != model:
                raise ValueError('Load the requested VLA model first.')
            if op == 'load':
                return 'VLA ready'
            if cancelled.is_set():
                return 'VLA canceled'
            self.adapter.play(params['task_instruction'], params['duration_s'], cancelled, playing)
            return 'VLA canceled' if cancelled.is_set() else 'VLA playback completed'
        finally:
            with self.control:
                self.current = None
            finished.set()
            watcher.join()
            self.lock.release()


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(3)
        player = self.server.player
        try:
            packet = json.loads(self.request.recv(MAX_PACKET))
            if packet['command'] == 'execute':
                self.request.setblocking(True)
                response = dict(state='done', message=player.execute(packet, self.request))
            elif packet['command'] == 'instruction':
                response = player.update(packet)
            elif packet['command'] == 'options':
                response = dict(state='ready', loaded=player.loaded, **player.adapter.options())
            else:
                raise ValueError('Invalid VLA command.')
        except Exception as exc:
            response = dict(state='failed', message=str(exc)[:500] or type(exc).__name__)
        try:
            send(self.request, response)
        except OSError:
            pass


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    socket_type = socket.SOCK_SEQPACKET

    def __init__(self, folder, adapter):
        self.player = Playback(adapter)
        self.path = Path(folder) / 'vla.sock'
        with socket_path(folder) as path:
            if self.path.is_socket():
                with socket.socket(socket.AF_UNIX, self.socket_type) as check:
                    check.settimeout(1)
                    try:
                        check.connect(path)
                    except ConnectionRefusedError:
                        self.path.unlink()
                    else:
                        raise RuntimeError('VLA worker already running')
            super().__init__(path, Handler)
            self.path.chmod(0o600)
            self.inode = self.path.stat().st_ino

    def server_close(self):
        self.player.stopping.set()
        super().server_close()
        if hasattr(self, 'inode') and self.path.exists() and self.path.stat().st_ino == self.inode:
            self.path.unlink()
