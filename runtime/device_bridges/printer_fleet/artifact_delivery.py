"""Short-lived X2D artifact service when the control server listens on loopback only."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from utils.bambu_material_priority import material_artifact_path

_NETWORKS = tuple(
    ipaddress.ip_network(value) for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)
_LOCK = threading.RLock()
_SERVERS = {}
FAILURE = "BAMBU_LOCAL_ARTIFACT_DELIVERY_UNAVAILABLE"


def lan_pair(host, peer):
    try:
        return host != peer and all(
            any(ipaddress.IPv4Address(value) in network for network in _NETWORKS)
            for value in (host, peer)
        )
    except ValueError:
        return False


@dataclass(frozen=True)
class _Export:
    root: Path
    path: Path
    sha256: str
    peer: str
    expires: float

    def intact_path(self):
        return (
            self.path.resolve() == self.path
            and self.path.parent.parent == self.root
            and self.path.is_file()
        )


class _Reader(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # URLs contain private transfer tokens.

    def do_HEAD(self):
        self._serve(False)

    def do_GET(self):
        self._serve(True)

    def _serve(self, body):
        owner = self.server.owner
        peer = self.client_address[0]
        with _LOCK:
            export = owner.exports.get(self.path)
            if (
                not export
                or export.expires <= time.monotonic()
                or peer not in (owner.address[0], export.peer)
            ):
                export = None
        if not export:
            return self.send_error(404)
        # Never send bytes from a reopened file after checking its digest. A
        # concurrent reslice cannot replace the contents of this snapshot.
        try:
            with tempfile.SpooledTemporaryFile(max_size=2**22) as snapshot:
                if not export.intact_path():
                    return self.send_error(409)
                with export.path.open("rb") as source:
                    shutil.copyfileobj(source, snapshot, 1024**2)
                size = snapshot.tell()
                snapshot.seek(0)
                if hashlib.file_digest(snapshot, "sha256").hexdigest() != export.sha256:
                    return self.send_error(409)
                start, end = 0, size - 1
                range_value = self.headers.get("Range")
                if range_value is not None:
                    match = re.fullmatch(r"bytes=([0-9]{1,18})-([0-9]{0,18})", range_value)
                    if not match:
                        return self.send_error(416)
                    start, end = int(match[1]), min(end, int(match[2] or end))
                    if not 0 <= start <= end:
                        return self.send_error(416)
                self.send_response(206 if range_value else 200)
                if range_value:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(end - start + 1))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                if not body:
                    return
                snapshot.seek(start)
                remaining = end - start + 1
                while remaining:
                    chunk = snapshot.read(min(1024**2, remaining))
                    if not chunk:
                        return
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
                self.wfile.flush()
                if peer == export.peer and start == 0 and end == size - 1:
                    with _LOCK:
                        if owner.exports.get(self.path) is export:
                            owner.exports.pop(self.path)
        except OSError:
            self.close_connection = True


class _HTTP(ThreadingHTTPServer):
    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(12)
        return connection, address

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


class _Server(threading.Thread):
    def __init__(self, address):
        super().__init__(daemon=True, name="x2d-artifact")
        self.address = address
        self.exports = {}
        self.server = _HTTP(address, _Reader)
        self.server.owner = self
        self.server.slots = threading.BoundedSemaphore(4)
        self.server.timeout = 0.25

    def run(self):
        try:
            while True:
                with _LOCK:
                    now = time.monotonic()
                    self.exports = {k: v for k, v in self.exports.items() if v.expires > now}
                    if not self.exports:
                        self.close()
                        return
                self.server.handle_request()
        finally:
            with _LOCK:
                self.close()

    def close(self):
        if _SERVERS.get(self.address) is self:
            self.server.server_close()
            del _SERVERS[self.address]


def _register(address, peer, root, path, digest, route, *, ttl=180):
    export = _Export(root.resolve(), path, digest, peer, time.monotonic() + ttl)
    if (
        not re.fullmatch(r"[a-f0-9]{32}", path.parent.name)
        or not re.fullmatch(r"[a-zA-Z0-9_.-]+\.(?:3mf|gcode)", path.name, re.IGNORECASE)
        or route != f"/printer-artifacts/bambu/{path.parent.name}/{path.name}"
        or not export.intact_path()
    ):
        raise ValueError("Export path is not the bound artifact")
    with path.open("rb") as fd:
        if hashlib.file_digest(fd, "sha256").hexdigest() != digest or not path.stat().st_size:
            raise ValueError("Export changed before transfer")
    with _LOCK:
        server = _SERVERS.get(address)
        if server is None:
            server = _SERVERS[address] = _Server(address)
        previous = server.exports.get(route)
        if previous and (
            previous.peer != peer or previous.sha256 != digest or previous.path != path
        ):
            raise ValueError("Endpoint belongs to a different export")
        if not previous and len(server.exports) >= 32:
            raise ValueError("Pending artifact limit reached")
        server.exports[route] = export
        if not server.is_alive():
            server.start()
        return server


def close_deliveries():
    with _LOCK:
        threads = list(_SERVERS.values())
        for thread in threads:
            thread.exports.clear()
    for thread in threads:
        thread.join(timeout=2)


def _destination(manager, url):
    from utils.launcher_settings import load_launcher_settings

    from .instances import LAN, adapter_for

    parsed = urlsplit(url)
    profile, _ = manager.fleet_selection()
    if (
        not profile.verified
        or not profile.enabled
        or profile.read_only
        or profile.protocol != LAN
        or parsed.scheme != "http"
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
    ):
        return None
    connection = adapter_for(profile.protocol)(profile.connection_memory_path).load()
    peer = connection.get("host")
    if not peer or not parsed.hostname or not lan_pair(parsed.hostname, peer):
        return None
    runtime = manager.paths.runtime_root if manager.paths else manager.repo_root / "runtime"
    settings = load_launcher_settings(manager.repo_root, runtime)
    if (
        settings.host not in {"127.0.0.1", "localhost", "::1"}
        or parsed.port != settings.port
        or manager._detect_printer_reachable_host(peer) != parsed.hostname
    ):
        return None
    return (parsed.hostname, settings.port), peer


def mark_local_export(manager, record):
    """Only automatic URLs on this desktop can opt into temporary delivery."""
    from .dispatch import revision

    if _destination(manager, record["url"]):
        record["delivery_revision"] = revision(manager, manager.fleet_selection()[0])


def refresh(manager, url, plate_id):
    """Renew a validated export just before publish, without issuing a printer command."""
    from .dispatch import revision

    if not isinstance(url, str) or not url.startswith("http://"):
        return ""
    try:
        path = material_artifact_path(url, manager.repo_root, paths=manager.paths)
        if path is None:
            return ""
        record_file = Path(f"{path}.finish.json")
        if not record_file.is_file():
            return ""
        record = json.loads(record_file.read_text(encoding="utf-8"))
        if "delivery_revision" not in record:
            return ""
        profile, _ = manager.fleet_selection()
        target = _destination(manager, url)
        if (
            not target
            or record["url"] != url
            or record["plate"] != int(plate_id)
            or profile.profile_id != record["printer"]
            or revision(manager, profile) != record["delivery_revision"]
        ):
            return FAILURE
        _register(
            *target,
            manager.artifact_root / "bambu_http_exports",
            path,
            record["sha256"],
            urlsplit(url).path,
        )
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        return FAILURE
    return ""
