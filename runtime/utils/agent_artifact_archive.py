"""Execution-scoped evidence inside the existing run artifact filesystem.

This observes agent/tool calls; it never retries a call or changes device gates.
Archive failures are reported independently of the agent's scientific outcome.
"""
from __future__ import annotations

import asyncio
from contextvars import ContextVar
from datetime import datetime, timezone
from functools import lru_cache, wraps
import hashlib
from inspect import getattr_static
import json
import logging
from pathlib import Path
import re
import threading
from types import MemberDescriptorType
from typing import Any
import zlib
from uuid import uuid4
from urllib.parse import unquote, urlsplit, parse_qs

from utils import mesh_evidence

_CURRENT: ContextVar[Any] = ContextVar("agent_artifact_execution", default=None)
_LOOP: ContextVar[Any] = ContextVar("artifact_stage_loop", default=None)
_LOG = logging.getLogger(__name__)
_SECRET = re.compile(
    r"(^|_)(password|passwd|secret|token|api_key|access_code|internal_key|pairing_code|authorization|credential)(s|$)",
    re.I,
)
_EXTENSIONS = {".csv", ".json", ".jsonl", ".png", ".jpg", ".jpeg", ".svg", ".webp",
               ".stl", ".3mf", ".gcode", ".txt", ".log", ".inp", ".dat", ".frd", ".mp4", ".rrd",
               ".pdf", ".md", ".yaml", ".yml", ".npz", ".npy", ".parquet", ".ply", ".glb", ".webm"}
_PRESERVATION_SINK = None


def set_preservation_sink(sink):
    global _PRESERVATION_SINK
    _PRESERVATION_SINK = sink


def resolve_artifact_reference(value, project_root: Path, run_dir: Path) -> Path | None:
    """Resolve local evidence URLs without HTTP, other runs, or path traversal."""
    text = str(value)
    if not text.strip() or text in {"unknown", "none", "physical_print", "virtual"}:
        return None
    if text.startswith('/api/'):
        parsed = urlsplit(text)
        path = unquote(parsed.path)
        prefix = f'/api/runs/{run_dir.name}/artifact-file/'
        planning = f'/api/planning/artifacts/{run_dir.name}/'
        if path.startswith(prefix):
            resolved = (run_dir / path[len(prefix):]).resolve()
        elif path.startswith(planning):
            relative = path[len(planning):]
            resolved = (run_dir / 'planning' / relative).resolve()
            if not resolved.exists():
                resolved = (run_dir / 'specimens' / relative).resolve()
        elif path == '/api/lerobot/visualization/file':
            # The capture allowlist below still applies; never trust a URL as authority.
            candidate = parse_qs(parsed.query).get('path', [''])[0]
            return Path(candidate).resolve() if candidate else None
        else:
            return None
        return resolved if resolved.is_relative_to(run_dir.resolve()) else None
    if '://' in text:
        return None
    candidate = Path(text)
    return (candidate if candidate.is_absolute() else project_root / candidate).resolve()


def current_execution():
    return _CURRENT.get()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe(value: Any) -> str:
    text = str(value)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,179}", text):
        raise ValueError("Invalid artifact identity")
    return text


@lru_cache(maxsize=2048)
def _short_secret_field(name: str) -> bool:
    return bool(_SECRET.search(name))


def _secret_field(name: str) -> bool:
    # Repeated field names dominate long histories. Bound both cache
    # dimensions and never retain field values.
    return _short_secret_field(name) if len(name) <= 128 else bool(_SECRET.search(name))


_JSON_SCALARS = (str, int, float, bool, type(None))


def _public(value: Any) -> Any:
    if type(value) in _JSON_SCALARS:
        return value
    if isinstance(value, dict):
        return {str(k): "[REDACTED]" if _secret_field(str(k)) else _public(v) for k, v in value.items()}
    if isinstance(value, (tuple, list, set)):
        return [_public(v) for v in value]
    if hasattr(value, "model_dump"):
        return _public(value.model_dump(mode="json"))
    return value


_INPUT_CACHE_BYTES = 16 * 1024 * 1024
_INPUT_CACHE_ROWS = 1024


class _LedgerRows(dict):
    """Unmodified runtime records requiring JSON-mode conversion on a cache miss."""


def _input_state(state, cache):
    # Keep the exact field order of this model. Other state implementations
    # and non-string ledger keys retain their own serialization contract.
    from orchestrator.state import OrchestratorState
    if type(state) is OrchestratorState and cache is not None:
        ledger = state.run_metadata.get("orchestrator_checkpoints")
        if type(ledger) is dict and ledger and all(type(k) is str for k in ledger):
            metadata = {**state.run_metadata, "orchestrator_checkpoints": {}}
            snapshot = state.model_copy(update={"run_metadata": metadata}).model_dump(mode="json")
            snapshot["run_metadata"]["orchestrator_checkpoints"] = _LedgerRows(ledger)
            return snapshot
    return state.model_dump(mode="json")


def _write_input(handle, value: Any, checkpoint_cache=None):
    """Write the full snapshot in order, without copying the entire history twice."""
    def encode(item):
        return json.dumps(_public(item), separators=(",", ":"), ensure_ascii=False, default=str)

    run_id = value["state"].get("run_id") if isinstance(value, dict) and isinstance(value.get("state"), dict) else None
    previous = checkpoint_cache or {}
    old_rows = previous.get("rows", {}) if previous.get("run_id") == run_id else {}
    old_checksums = previous.get("checksums", {})
    updated, checksums = {}, {}
    remaining = _INPUT_CACHE_BYTES

    def encoded_checkpoint(record, *, raw):
        from pydantic_core import to_json, to_jsonable_python

        def fresh():
            return encode(to_jsonable_python(record, by_alias=False) if raw else record)

        # Do not infer that a consumed record is unchanged from its ID or revision.
        nonlocal remaining
        if (checkpoint_cache is None or not run_id or not isinstance(record, dict) or remaining <= 0
                or record.get("status") != "consumed" or len(updated) >= _INPUT_CACHE_ROWS):
            return fresh()
        try:
            fingerprint = hashlib.sha256(to_json(record, by_alias=False, inf_nan_mode="constants")).digest()
        except (TypeError, ValueError, OverflowError):
            return fresh()
        compressed = old_rows.get(fingerprint) if type(old_rows) is dict else None
        # A valid zlib stream alone does not bind a row to its ledger entry.
        if type(compressed) is bytes and len(compressed) <= remaining and type(old_checksums) is dict:
            checksum = hashlib.sha256(compressed).digest()
            if old_checksums.get(fingerprint) != checksum:
                compressed = None
        else:
            compressed = None
        if compressed is not None:
            try:
                text = zlib.decompress(compressed).decode("utf-8")
            except (TypeError, zlib.error, UnicodeDecodeError):
                compressed = None
        if compressed is None:
            # Cache only the redacted representation, never the raw serialized value.
            text = fresh()
            compressed = zlib.compress(text.encode("utf-8"), 1)
            checksum = hashlib.sha256(compressed).digest()
        if len(compressed) <= remaining and fingerprint not in updated:
            updated[fingerprint] = compressed
            checksums[fingerprint] = checksum
            remaining -= len(compressed)
        return text

    def write_map(mapping, path):
        if not isinstance(mapping, dict) or not all(type(k) is str for k in mapping):
            handle.write(encode(mapping))
            return
        handle.write("{")
        for i, (key, item) in enumerate(mapping.items()):
            if i:
                handle.write(",")
            handle.write(json.dumps(key, ensure_ascii=False))
            handle.write(":")
            if _secret_field(key):
                handle.write('"[REDACTED]"')
            elif not path:
                handle.write(encoded_checkpoint(item, raw=type(mapping) is _LedgerRows))
            elif key == path[0]:
                write_map(item, path[1:])
            else:
                handle.write(encode(item))
        handle.write("}")

    # Only split the path to the ledger and the ledger's direct children.
    # Bulk JSON encoding still handles each individual execution.
    write_map(value, ("state", "run_metadata", "orchestrator_checkpoints"))
    return {"run_id": run_id, "rows": updated, "checksums": checksums}


def _json(path: Path, value: Any, *, checkpoint_cache=None) -> None:
    next_cache = None
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8") as handle:
            # Keep each input independently readable, including every prior
            # checkpoint. Avoid Python's indented, per-token streaming loop.
            if path.name == "input.json":
                next_cache = _write_input(handle, value, checkpoint_cache)
            else:
                json.dump(_public(value), handle, indent=2, ensure_ascii=False, default=str)
        temporary.replace(path)
        if checkpoint_cache is not None and next_cache is not None:
            checkpoint_cache.update(next_cache)
    finally:
        temporary.unlink(missing_ok=True)


def _error(state, exc: Exception) -> None:
    # Do not serialize arbitrary exception text containing credentials.
    try:
        error = {"at": _now(), "code": type(exc).__name__, "component": "artifact_archive"}
        previous = state.run_metadata.get("artifact_archive_errors")
        errors = previous if isinstance(previous, list) else []
        state.run_metadata["artifact_archive_errors"] = [*errors[-99:], error]
        _LOG.warning("Agent artifact preservation incomplete: %s", type(exc).__name__)
    except Exception:
        # Reporting a storage problem must never become an agent/device failure.
        pass


def _file_candidates(value: Any, key: str = "result"):
    if isinstance(value, dict):
        for name, child in value.items():
            if _SECRET.search(str(name)) or str(name) in {"artifact_execution", "checkpoint_path", "policy_path", "model_path"}:
                continue
            yield from _file_candidates(child, f"{key}.{name}")
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            yield from _file_candidates(child, f"{key}[{index}]")
    elif isinstance(value, (str, Path)):
        text = str(value)
        if not text.strip() or text in {"unknown", "none", "physical_print", "virtual"}:
            return
        if len(text) < 4096 and "\n" not in text and "://" not in text:
            path = Path(text)
            if path.suffix.lower() in _EXTENSIONS or key.endswith(("_path", ".path", "_file")):
                yield key, path


def _copy_snapshot(source: Path, temp: Path, remaining: int) -> tuple[str, int]:
    """Bound reads even if a producer keeps appending."""
    digest = hashlib.sha256()
    size = 0
    with source.open("rb") as src, temp.open("xb") as dst:
        while remaining:
            chunk = src.read(min(1024 * 1024, remaining))
            if not chunk:
                break
            dst.write(chunk)
            digest.update(chunk)
            size += len(chunk)
            remaining -= len(chunk)
    return digest.hexdigest(), size


class AgentArtifactExecution:
    """One invocation, with an exclusive on-disk attempt number and frozen identity."""

    def __init__(self, run_root: Path, state, agent: str, *, paths=None, reference_roots=None):
        self.state = state
        self.run_root = Path(run_root).resolve()
        self.run_dir = (self.run_root / _safe(state.run_id)).resolve()
        if not self.run_dir.is_relative_to(self.run_root):
            raise ValueError("Archive run directory escapes run root")
        self.project_root = paths.repository_root if paths is not None else self.run_root.parent
        memory = paths.memory_root if paths is not None else self.project_root / "memory"
        artifacts = paths.artifact_root if paths is not None else self.project_root / "artifacts"
        self.reference_roots = tuple(Path(root).resolve() for root in reference_roots) if reference_roots is not None else (
            self.run_root, artifacts, memory / "equipment_runtime", memory / "knowledge",
            Path('/tmp/atr_lerobot_latest_frame'), Path('/tmp/atr_specimen_pose_from_lerobot'),
            Path('/tmp/atr_specimen_pose_pending'), Path('/tmp/atr_active_robot_cam_request'))
        loop_index = int(state.loop_count)
        if loop_index < 0:
            raise ValueError("Negative loop index")
        parent = self.run_dir / "runtime" / "loops" / f"loop-{loop_index + 1:06d}" / _safe(agent)
        if not parent.resolve().is_relative_to(self.run_dir):
            raise ValueError("Archive attempt directory escapes run")
        parent.mkdir(parents=True, exist_ok=True)
        # mkdir is the cross-process arbiter, not an in-memory counter.
        attempt = 1
        while True:
            self.directory = parent / f"attempt-{attempt:06d}"
            try:
                self.directory.mkdir()
                break
            except FileExistsError:
                attempt += 1
        self.lock = threading.RLock()
        self.owner_task = asyncio.current_task()
        self.errors: list[str] = []
        self.closed = False
        self.pending_tools = 0
        self._seen: set[tuple[str, str]] = set()
        self._captured_meshes: dict[Path, tuple[int, ...]] = {}
        specimen = state.current_experiment_spec.get("specimen_id")
        self.manifest = {
            "schema": "atr.agent_artifact_execution.v1", "run_id": state.run_id,
            "loop_index": loop_index, "loop_number": loop_index + 1,
            "agent": agent, "stage": state.stage.value, "attempt_index": attempt,
            "execution_id": uuid4().hex, "specimen_id": str(specimen or ""),
            "experiment_id": state.experiment_id, "started_at": _now(),
            "runtime_mode": state.mode.value,
            "status": "running", "archive_status": "recording", "artifacts": [],
            "events_path": self.relative(self.directory / "events.jsonl"),
            "manifest_path": self.relative(self.directory / "manifest.json"),
        }
        try:
            from knowledge.markdown_runtime import applicability_for
            self.manifest["knowledge_applicability"] = applicability_for(state)
        except (ValueError, TypeError, AttributeError) as exc:
            self.manifest["knowledge_scope_error"] = type(exc).__name__
        _json(self.directory / "manifest.json", self.manifest)

    def relative(self, path: Path) -> str:
        return path.relative_to(self.run_dir).as_posix()

    def descriptor(self) -> dict[str, Any]:
        return {key: self.manifest[key] for key in ("run_id", "loop_index", "loop_number", "agent", "stage",
                "attempt_index", "execution_id", "specimen_id", "manifest_path", "status", "archive_status")}

    def event(self, kind: str, payload: Any) -> None:
        with self.lock:
            with (self.directory / "events.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({"at": _now(), "event": kind, "payload": _public(payload)}, default=str) + "\n")

    def refresh_status(self) -> None:
        self.manifest["archive_errors"] = list(self.errors)
        self.manifest["pending_tools"] = self.pending_tools
        incomplete = self.errors or any(item["status"] != "copied" for item in self.manifest["artifacts"])
        self.manifest["archive_status"] = "incomplete" if incomplete else (
            "recording" if self.pending_tools or not self.closed else "complete")

    def capture(self, payload: Any) -> None:
        with self.lock:
            for key, candidate in _file_candidates(payload):
                source = resolve_artifact_reference(candidate, self.project_root, self.run_dir)
                if source is None:
                    continue
                if source.is_relative_to(self.directory):
                    continue
                item = {"key": key, "source_path": str(source), "status": "external"}
                if not any(source.is_relative_to(root) for root in self.reference_roots):
                    if item not in self.manifest["artifacts"]:
                        self.manifest["artifacts"].append(item)
                    continue
                if not source.is_file():
                    item["status"] = "missing"
                    if item not in self.manifest["artifacts"]:
                        self.manifest["artifacts"].append(item)
                    continue
                target_dir = self.directory / "files"
                temp = target_dir / f".{uuid4().hex}.tmp"
                try:
                    target_dir.mkdir(exist_ok=True)
                    if target_dir.resolve() != target_dir:
                        raise OSError("Unexpected link in evidence directory")
                    before = source.stat()
                    mesh = source.suffix.lower() == ".stl"
                    version = mesh_evidence.fingerprint(before)
                    if mesh and self._captured_meshes.get(source) == version:
                        continue
                    checksum = mesh_evidence.reuse_snapshot(self.run_dir, source, before, temp) if mesh else None
                    size = before.st_size
                    if checksum is None:
                        checksum, size = _copy_snapshot(source, temp, size)
                    stable = size == before.st_size and version == mesh_evidence.fingerprint(source.stat())
                    if stable and (str(source), checksum) in self._seen:
                        continue
                    name = re.sub(r"[^A-Za-z0-9_.-]", "_", source.name)[-120:]
                    target = target_dir / f"{checksum}_{name}"
                    temp.replace(target)
                    item.update(path=self.relative(target), sha256=checksum, size_bytes=size,
                                status="copied" if stable else "partial", captured_at=_now())
                    if stable:
                        self._seen.add((str(source), checksum))
                        if mesh:
                            mesh_evidence.remember_snapshot(self.run_dir, target, size, checksum)
                            self._captured_meshes[source] = version
                    self.manifest["artifacts"].append(item)
                except OSError as exc:
                    item.update(status="error", error=type(exc).__name__)
                    self.manifest["artifacts"].append(item)
                finally:
                    temp.unlink(missing_ok=True)
            self.refresh_status()
            _json(self.directory / "manifest.json", self.manifest)

    def finish(self, status: str, result: Any, summary: str = "") -> None:
        with self.lock:
            self.capture(result)
            _json(self.directory / "result.json", {"status": status, "summary": summary, "data": result})
            self.manifest.update(status=status, finished_at=_now(), result_path=self.relative(self.directory / "result.json"))
            self.closed = True
            self.refresh_status()
            self.event("agent_finished", {"status": status})
            _json(self.directory / "manifest.json", self.manifest)
            # Observe the already-completed archive; this never calls an agent,
            # model or device. Intake failure must not change its original outcome.
            try:
                from knowledge.markdown_runtime import ingest_archive_manifest
                receipt = ingest_archive_manifest(self.run_root, self.directory / "manifest.json")
                self.manifest["knowledge_intake"] = receipt
                _json(self.directory / "manifest.json", self.manifest)
            except Exception as exc:
                self.manifest["knowledge_intake"] = {"ok": False, "error": type(exc).__name__}
                _json(self.directory / "manifest.json", self.manifest)
                _error(self.state, exc)
            if _PRESERVATION_SINK is not None:
                try:
                    _PRESERVATION_SINK(self.run_dir)
                except Exception as exc:
                    _error(self.state, exc)


def archive_agent_run(function):
    """Opt-in context enables the same evidence contract for loop and direct calls."""
    @wraps(function)
    async def wrapped(self, state, ctx, *args, **kwargs):
        root = getattr(ctx, "artifact_run_root", None)
        active = current_execution()
        if not root or (active and not active.closed and active.owner_task is asyncio.current_task()
                        and active.state is state and active.manifest["agent"] == self.name):
            return await function(self, state, ctx, *args, **kwargs)
        execution = None
        try:
            execution = AgentArtifactExecution(Path(root), state, self.name, paths=getattr(ctx, "paths", None))
            # Avoid dispatching legacy __getattr__ hooks or arbitrary properties.
            # AgentContext uses a slot and ModuleRuntimeContext stores a plain dict.
            cache = getattr_static(ctx, "_archive_checkpoints", None)
            if type(cache) is MemberDescriptorType:
                try:
                    cache = cache.__get__(ctx)
                except AttributeError:
                    cache = None
            if type(cache) is not dict:
                cache = None
            _json(execution.directory / "input.json",
                  {"state": _input_state(state, cache), "args": args, "kwargs": kwargs},
                  **({"checkpoint_cache": cache} if cache is not None else {}))
            execution.event("agent_started", execution.descriptor())
        except Exception as exc:
            if execution:
                execution.errors.append(type(exc).__name__)
            _error(state, exc)
        token = _CURRENT.set(execution)
        try:
            result = await function(self, state, ctx, *args, **kwargs)
        except BaseException as exc:
            if execution:
                try:
                    await asyncio.to_thread(execution.finish,
                                            "cancelled" if isinstance(exc, asyncio.CancelledError) else "failed",
                                            {"error_type": type(exc).__name__})
                except Exception as archive_exc:
                    _error(state, archive_exc)
            raise
        else:
            if execution:
                try:
                    await asyncio.to_thread(execution.finish, "completed" if result.success else "failed", result.data, result.summary)
                    result.data["artifact_execution"] = execution.descriptor()
                except Exception as exc:
                    _error(state, exc)
            return result
        finally:
            _CURRENT.reset(token)
    return wrapped


def record_native_response(request, reply) -> None:
    """One wire response can contain several validated calls. Never archive their arguments here."""
    execution = current_execution()
    if not execution or execution.closed:
        return
    try:
        if reply.raw.get("mock") or not reply.tool_calls:
            return
        calls = request.validate_calls([call.wire() for call in reply.tool_calls])
        # Response IDs are local to this archive and cannot be used to replay a provider tool.
        execution.event("native_model_response", {
            "schema": "ax4lab.native_response.v1",
            "response_id": uuid4().hex,
            "functions": [call.name for call in calls],
        })
    except Exception as exc:
        # The caller still owns the original response. A reporting error must never retry inference.
        execution.errors.append(type(exc).__name__)
        _error(execution.state, exc)


def record_tool_artifact(kind: str, name: str, payload: Any) -> None:
    execution = current_execution()
    if execution:
        try:
            with execution.lock:
                if kind == "tool_started":
                    execution.pending_tools += 1
                elif kind in {"tool_result", "tool_failed"}:
                    execution.pending_tools = max(0, execution.pending_tools - 1)
                execution.event(kind, {"tool": name, "data": payload})
                if kind in {"tool_result", "evidence_result"}:
                    execution.capture(payload)
                execution.refresh_status()
                _json(execution.directory / "manifest.json", execution.manifest)
        except Exception as exc:
            execution.errors.append(type(exc).__name__)
            _error(execution.state, exc)


def archive_runtime_stage(function):
    """Freeze event ownership before Guardian increments the shared loop counter."""
    @wraps(function)
    async def wrapped(self, *args, **kwargs):
        token = _LOOP.set((id(self._state), int(self._state.loop_count)))
        try:
            return await function(self, *args, **kwargs)
        finally:
            _LOOP.reset(token)
    return wrapped


def append_loop_event(run_dir: Path, state, event: dict[str, Any]) -> None:
    """Preserve runtime routing/gate outcomes alongside agent artifacts."""
    try:
        payload = event.get("payload", {})
        result = payload.get("result", {}) if isinstance(payload, dict) else {}
        owner = result.get("artifact_execution", {}) if isinstance(result, dict) else {}
        scoped = _LOOP.get()
        stage_index = scoped[1] if scoped and scoped[0] == id(state) else state.loop_count
        index = int(event.get("loop_index", owner.get("loop_index", stage_index)))
        if index < 0:
            raise ValueError("Negative loop index")
        directory = Path(run_dir) / "runtime" / "loops" / f"loop-{index + 1:06d}"
        if not directory.resolve().is_relative_to(Path(run_dir).resolve()):
            raise ValueError("Loop event directory escapes run")
        directory.mkdir(parents=True, exist_ok=True)
        # Agent input snapshots carry full state; events retain their own full payload.
        record = {key: value for key, value in event.items() if key != "state"}
        record["loop_index"] = index
        with (directory / "events.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(_public(record), default=str) + "\n")
    except Exception as exc:
        _error(state, exc)


def list_executions(run_dir: Path, *, loop_index: int | None = None, agent: str | None = None) -> list[dict[str, Any]]:
    """Read disk history, including interrupted invocations; no live state needed."""
    run_dir = Path(run_dir).resolve()
    entries = []
    for path in sorted((run_dir / "runtime" / "loops").glob("loop-*/*/attempt-*/manifest.json")):
        if not path.resolve().is_relative_to(run_dir):
            continue
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
            if item.get("schema") != "atr.agent_artifact_execution.v1":
                continue
            if loop_index is not None and item.get("loop_index") != loop_index:
                continue
            if agent is not None and item.get("agent") != agent:
                continue
            item["streams"] = []
            for stream in sorted(path.parent.glob("streams/*/session.json")):
                if not stream.resolve().is_relative_to(run_dir):
                    continue
                try:
                    saved = json.loads(stream.read_text())
                    saved["path"] = stream.relative_to(run_dir).as_posix()
                    item["streams"].append(saved)
                except (OSError, ValueError):
                    continue
            item["invocation_archive_status"] = item["archive_status"]
            for stream in item["streams"]:
                if str(stream.get("status", "")).upper() not in {"STOPPED", "COMPLETED", "FAILED", "CANCELLED"}:
                    if item["archive_status"] != "incomplete":
                        item["archive_status"] = "recording"
                elif not stream.get("tracking_artifacts", {}).get("ok"):
                    item["archive_status"] = "incomplete"
            entries.append(item)
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            continue
    return entries
