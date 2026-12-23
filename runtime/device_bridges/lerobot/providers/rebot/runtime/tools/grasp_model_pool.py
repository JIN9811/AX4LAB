"""Local model workers. Each interpreter owns one resident model and its device context."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import threading
import time

from grasp_model_versions import model_versions

TOOLS = Path(__file__).resolve().parent
SCRIPTS = {
    "graspnet_infer.py": "graspnet",
    "yolo_grasp_infer.py": "yolo",
    "held_object_detect.py": "yolo",
    "foundationpose_infer.py": "foundationpose",
    "foundationpose_multiview.py": "foundationpose",
}
BACKENDS = {
    "graspnet": ("graspnet",),
    "yolo_obb": ("yolo",),
    "yolo_foundationpose": ("yolo", "foundationpose"),
}


class ModelError(RuntimeError):
    """The worker replied normally but could not process the request."""


class Worker:
    def __init__(self, command, log):
        parent, child = socket.socketpair()
        try:
            with log.open("ab") as output:
                self.process = subprocess.Popen(
                    [*command, "--fd", str(child.fileno())], pass_fds=(child.fileno(),),
                    stdout=output, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                    env={**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"},
                    start_new_session=True,
                )
        except BaseException:
            parent.close()
            raise
        finally:
            child.close()
        self.socket = parent

    def reply(self, deadline, canceled):
        chunks = bytearray()
        while not canceled():
            if time.monotonic() >= deadline:
                raise TimeoutError("Model worker timed out")
            if not select.select([self.socket], [], [], 0.1)[0]:
                continue
            block = self.socket.recv(4096)
            if not block:
                raise ConnectionError("Model worker exited before replying")
            chunks.extend(block)
            if len(chunks) > 65536:
                raise ValueError("Oversize model worker reply")
            if chunks.endswith(b"\n"):
                response = json.loads(chunks)
                if response.get("ok") is not True:
                    raise ModelError(str(response.get("error", "Inference failed")))
                return
        raise InterruptedError("Model operation canceled")

    def close(self):
        self.socket.close()
        if self.process.poll() is None:
            self.process.terminate()
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


class ModelPool:
    def __init__(self, backend, commands, log, versions=None):
        self.commands = dict(commands)
        self.backends = {key: names for key, names in BACKENDS.items()
                         if all(name in commands for name in names)}
        if backend not in self.backends:
            raise ValueError(f"Unsupported grasp backend: {backend}")
        self.backend = backend
        self.versions = dict(versions or {})
        self.log = log
        self.workers = {}
        self.operation = threading.Lock()
        self.lock = threading.Lock()
        self.closing = threading.Event()
        self.changing = {}
        self.errors = {}

    @classmethod
    def for_search(cls, args):
        def command(name, runtime, *options):
            return [str(runtime / "venv/bin/python"), str(TOOLS / "grasp_model_worker.py"),
                    "--model", name, "--runtime", str(runtime), *map(str, options)]
        return cls(args.grasp_backend, {
            "graspnet": command("graspnet", args.runtime),
            "yolo": command("yolo", args.yolo_runtime, "--config", args.yolo_config,
                            "--upstream", args.yolo_upstream),
            "foundationpose": command("foundationpose", args.foundation_runtime,
                                      "--config", args.foundation_config,
                                      "--upstream", args.foundation_runtime / "FoundationPose"),
        }, args.output / "models.log", versions=model_versions(args))

    def select_backend(self, backend):
        with self.operation, self.lock:
            if self.closing.is_set():
                raise RuntimeError("Search is shutting down")
            if backend not in self.backends:
                raise ValueError(f"Unsupported grasp backend: {backend}")
            self.backend = backend

    def status(self):
        with self.lock:
            models = {}
            for name in self.commands:
                worker = self.workers.get(name)
                alive = worker is not None and worker.process.poll() is None
                if worker is not None and not alive:
                    self.errors.setdefault(name, "Model worker exited")
                error = self.errors.get(name, "")
                state = "ready" if alive else "unloaded"
                if error:
                    state = "error"
                models[name] = {"loaded": alive, "pid": worker.process.pid if alive else None,
                                "version": self.versions.get(name), "error": error,
                                "state": self.changing.get(name, state)}
            required = self.backends[self.backend]
            error = "; ".join(f"{name}: {self.errors[name]}" for name in required if name in self.errors)
            state = next((self.changing[name] for name in required if name in self.changing), None)
            if state is None:
                count = sum(models[name]["loaded"] for name in required)
                if error:
                    state = "error"
                elif count == len(required):
                    state = "ready"
                else:
                    state = "partial" if count else "unloaded"
            return dict(backend=self.backend, state=state, models=models, error=error,
                        backends={key: list(names) for key, names in self.backends.items()})

    def _targets(self, name):
        if name is None:
            return self.backends[self.backend]
        if name not in self.commands:
            raise ValueError(f"Unknown grasp model: {name}")
        return (name,)

    @contextmanager
    def _changing(self, names, state):
        with self.lock:
            self.changing.update(dict.fromkeys(names, state))
        try:
            yield
        finally:
            with self.lock:
                self.changing.clear()

    def _release(self, names):
        with self.lock:
            workers = [self.workers.pop(name) for name in names if name in self.workers]
        for worker in workers:
            worker.close()

    def load(self, name=None):
        with self.operation:
            if self.closing.is_set():
                raise RuntimeError("Search is shutting down")
            targets = self._targets(name)
            models = self.status()["models"]
            missing = [target for target in targets if not models[target]["loaded"]]
            with self._changing(missing, "loading"):
                self._release(missing)  # Close any exited workers before retrying.
                started = []
                for target in missing:
                    try:
                        worker = self._start(self.commands[target])
                    except Exception as exc:
                        self._release(started)
                        with self.lock:
                            self.errors[target] = str(exc)
                        raise RuntimeError(f"Could not load {target}: {exc} (see {self.log})") from exc
                    with self.lock:
                        self.workers[target] = worker
                        self.errors.pop(target, None)
                    started.append(target)

    def _start(self, command):
        worker = Worker(command, self.log)
        try:
            worker.reply(time.monotonic() + 115, self.closing.is_set)
        except BaseException:
            worker.close()
            raise
        return worker

    @contextmanager
    def prepare_foundation_config(self, config):
        """Keep the previous worker usable until the durable STL selection commits."""
        with self.operation:
            if self.closing.is_set():
                raise RuntimeError("Search is shutting down")
            current = self.commands.get("foundationpose")
            if current is None:
                # Record the selection for the next FoundationPose session.
                yield
                return
            command = current.copy()
            command[command.index("--config") + 1] = str(config)
            if command == current:
                yield
                return
            previous = self.workers.get("foundationpose")
            replacement = None
            try:
                if previous is not None and previous.process.poll() is None:
                    replacement = self._start(command)
                yield
            except BaseException:
                if replacement is not None:
                    replacement.close()
                raise
            with self.lock:
                self.commands["foundationpose"] = command
                if replacement is not None:
                    self.workers["foundationpose"] = replacement
            if previous is not None and replacement is not None:
                previous.close()

    def _unload(self, names):
        with self._changing(names, "unloading"):
            self._release(names)
            with self.lock:
                for name in names:
                    self.errors.pop(name, None)

    def unload(self, name=None):
        with self.operation:
            self._unload(self._targets(name))

    def infer(self, script, args, timeout, canceled):
        with self.operation:
            status = self.status()
            name = SCRIPTS[script]
            if not status["models"].get(name, {}).get("loaded"):
                raise RuntimeError(f"{name} is not loaded for {self.backend}; run rebot-grasp load")
            if canceled() or self.closing.is_set():
                raise InterruptedError("Inference canceled")
            worker = self.workers[name]
            try:
                worker.socket.sendall((json.dumps({"script": script, "argv": list(map(str, args))}) + "\n").encode())
                worker.reply(time.monotonic() + timeout, lambda: canceled() or self.closing.is_set())
            except ModelError:
                raise  # A rejected scene can be followed by another capture.
            except Exception as exc:
                self._release((name,))  # An interrupted request must never answer a later capture.
                with self.lock:
                    self.errors[name] = str(exc)
                raise RuntimeError(f"{name} worker interrupted: {exc}; reload models") from exc

    def close(self):
        self.closing.set()
        with self.operation:
            self._unload(tuple(self.commands))
