"""Read-only output metadata shared by Live, Runtime IDE and Replay.

The run-relative path identifies the stored bytes. Classification is a view,
not a filename convention for assigning an owner or inferring trial success.
"""
from pathlib import Path
import re
from urllib.parse import quote

from utils.agent_artifact_archive import list_executions


_IMAGES = {".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif"}
_TEXT = {".json", ".jsonl", ".md", ".txt", ".csv", ".tsv", ".log", ".yaml", ".yml", ".gcode"}
_GROUPS = {
    "geometry": {".stl", ".obj", ".step", ".stp", ".3mf", ".ply", ".glb", ".gltf", ".iges"},
    "fabrication": {".gcode", ".bgcode", ".gco"},
    "data": {".csv", ".tsv", ".parquet", ".npy", ".npz", ".h5", ".hdf5", ".xlsx", ".xls", ".json"},
    "figures": _IMAGES,
    "media": {".mp4", ".avi", ".mov", ".webm", ".mkv", ".wav", ".m4v"},
    "reports": {".pdf", ".doc", ".docx", ".html", ".htm", ".md", ".pptx"},
    "records": {".jsonl", ".log", ".yaml", ".yml", ".toml", ".ini", ".txt"},
}
_BY_SUFFIX = {suffix: key for key, extensions in _GROUPS.items() for suffix in extensions}
_RECORDS = {"manifest.json", "events.jsonl", "input.json", "result.json", "session.json", "index.json"}


def preview_kind(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in _IMAGES:
        return "image"
    if suffix in _TEXT:
        return "text"
    return "mesh" if suffix == ".stl" else "download"


def output_metadata(relative: Path, owner: dict, modified_at: float) -> dict:
    name = re.sub(r"^[a-f0-9]{32,64}_", "", relative.name.lower())
    group = _BY_SUFFIX.get(relative.suffix.lower(), "other")
    if name.endswith(".gcode.3mf"):
        group = "fabrication"
    elif name in _RECORDS or relative.parts[0] in {"review", "recovery"}:
        group = "records"
    source = "run"
    if owner.get("manifest_path"):
        source = {"files": "snapshot", "streams": "stream", "derived": "derived"}.get(
            relative.parts[5], "invocation"
        )
    return {"output_group": group, "source_kind": source, "execution_status": owner.get("status"),
            "modified_at": modified_at}


def live_inventory(run_dir: Path, run_id: str, *, loop_index=None, agent=None, attempt_index=None):
    """Scan manifests once for both execution and file rows, even for a filtered view."""
    criteria = {k: v for k, v in (("loop_index", loop_index), ("agent", agent),
                                   ("attempt_index", attempt_index)) if v is not None}

    def matches(row):
        return all(row.get(k) == v for k, v in criteria.items())

    executions = [entry for entry in list_executions(run_dir) if matches(entry)]
    owners = {Path(entry["manifest_path"]).parent: entry for entry in executions}
    artifacts = []
    for item in sorted(run_dir.rglob("*")):
        if item.name.startswith(".") and item.name.endswith(".tmp"):
            continue
        relative = item.relative_to(run_dir)
        parts = relative.parts
        owner = owners.get(Path(*parts[:5]), {}) if len(parts) >= 6 else {}
        if len(parts) == 4 and parts[:2] == ("runtime", "loops") and re.fullmatch(r"loop-\d+", parts[2]):
            number = int(parts[2][5:])
            owner = {"loop_index": number - 1, "loop_number": number, "agent": "orchestrator_agent"}
        if not matches(owner):
            continue
        try:
            if not item.is_file() or not item.resolve().is_relative_to(run_dir):
                continue
            stat = item.stat()
        except (FileNotFoundError, NotADirectoryError):
            # A producer can publish a temporary output between scandir and stat.
            continue
        rel = relative.as_posix()
        url = f"/api/runs/{quote(run_id, safe='')}/artifact-file/{quote(rel, safe='/')}"
        artifact_id = f"{run_id}::{quote(rel, safe='')}"
        kind = preview_kind(item)
        artifacts.append({
            "artifact_id": artifact_id, "run_id": run_id, "path": rel, "name": item.name,
            "suffix": item.suffix, "size_bytes": stat.st_size, "kind": "artifact",
            "preview_kind": kind, "previewable": kind in {"image", "text"},
            "url": url, "download_url": url + "?download=1",
            "compat_url": f"/api/artifacts/{quote(artifact_id, safe='')}",
            **{key: owner.get(key) for key in ("loop_index", "loop_number", "agent", "attempt_index",
                                               "execution_id", "specimen_id")},
            "archive_status": owner.get("archive_status", "legacy"),
            **output_metadata(relative, owner, stat.st_mtime),
        })
    return {"ok": True, "run_id": run_id, "run_dir": str(run_dir), "artifacts": artifacts,
            "executions": executions}
