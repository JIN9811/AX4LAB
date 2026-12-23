"""Run artifacts: AX4LAB web interface."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote
from typing import Any
from fastapi import HTTPException
from utils.ids import is_run_id


def bind_run_artifacts(services):
    def _safe_run_dir(run_id: str) -> Path:
        """Resolve a run directory under run_root without allowing path traversal."""
        safe = "".join(ch if ch.isalnum() or ch in {"-", "_", "."} else "-" for ch in run_id).strip(".-")
        if not safe:
            raise HTTPException(status_code=400, detail="run_id cannot be empty")
        root = services.controller._deps.run_root.resolve()
        run_dir = (root / safe).resolve()
        try:
            run_dir.relative_to(root)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="run_id escapes run root") from exc
        return run_dir

    def _safe_run_artifact_path(run_id: str, artifact_path: str) -> Path:
        """Resolve one artifact path under a safe run directory."""
        run_dir = services._safe_run_dir(run_id)
        artifact = (run_dir / artifact_path).resolve()
        try:
            artifact.relative_to(run_dir)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="artifact path escapes run directory") from exc
        if not artifact.exists() or not artifact.is_file():
            raise HTTPException(status_code=404, detail="Run artifact not found")
        return artifact

    def _current_run_id() -> str:
        """Return current controller run id."""
        return str(services.controller._state.run_id or "")

    def _artifact_run_dir(run_id: str) -> Path:
        run_dir = services._safe_run_dir(run_id)
        if not run_dir.is_dir():
            raise HTTPException(status_code=404, detail=f"Unknown run_id={run_id}")
        return run_dir

    def _artifact_items_for_run(run_id: str) -> tuple[Path, list[dict[str, object]]]:
        """Preserve the BO and analysis lookup interface."""
        from utils.artifact_catalog import live_inventory
        run_dir = _artifact_run_dir(run_id)
        return run_dir, live_inventory(run_dir, run_id)["artifacts"]

    def _attach_bo_artifact_urls(visualization: dict[str, Any], run_id: str) -> dict[str, Any]:
        """Attach the current step's server-rendered Matplotlib artifacts."""
        if not visualization or not run_id:
            return visualization
        step = int(visualization.get("step") or 0)
        suffixes = {
            ".png": "png_url",
            ".svg": "svg_url",
            ".csv": "csv_url",
        }
        expected = f"_bo_step_{step:03d}_posterior"
        try:
            _, items = services._artifact_items_for_run(run_id)
        except (HTTPException, OSError, ValueError):
            return visualization
        matched: dict[str, str] = {}
        for item in reversed(items):
            path = str(item.get("path") or "")
            path_suffix = Path(path).suffix.lower()
            key = suffixes.get(path_suffix)
            stem = Path(path).stem
            if path_suffix == ".png" and stem.endswith(expected + "_2d"):
                key = "surface_2d_url"
            elif path_suffix == ".png" and stem.endswith(expected + "_3d"):
                key = "surface_3d_url"
            elif not stem.endswith(expected):
                continue
            if key and key not in matched:
                matched[key] = str(item.get("url") or "")
        if not matched:
            return visualization
        enriched = dict(visualization)
        enriched["artifacts"] = {**dict(visualization.get("artifacts") or {}), **matched}
        return enriched

    def _attach_lhs_artifact_urls(visualization: dict[str, Any], run_id: str) -> dict[str, Any]:
        """Attach the current LHS step's dedicated publication artifacts."""
        if not visualization or not run_id:
            return visualization
        from experiments.lhs_progress import progress_fingerprint
        revision = progress_fingerprint(visualization)
        step = int(visualization.get("step") or 0)
        suffixes = {".png": "png_url", ".svg": "svg_url", ".csv": "csv_url", ".json": "json_url"}
        expected = f"_lhs_design_step_{step:03d}"
        try:
            _, items = services._artifact_items_for_run(run_id)
        except (HTTPException, OSError, ValueError):
            return visualization
        matched: dict[str, str] = {}
        for item in reversed(items):
            path = str(item.get("path") or "")
            key = suffixes.get(Path(path).suffix.lower())
            if key and expected in Path(path).stem and key not in matched:
                url = str(item.get("url") or "")
                matched[key] = f"{url}{'&' if '?' in url else '?'}v={revision}" if url else ""
        if not matched:
            return visualization
        enriched = dict(visualization)
        enriched["artifacts"] = {**dict(visualization.get("artifacts") or {}), **matched}
        return enriched

    def _parse_artifact_id(artifact_id: str, run_id: str | None = None) -> tuple[str, str]:
        """Decode a package-compatibility artifact id into run id and artifact path."""
        raw = unquote(str(artifact_id or "").strip())
        if "::" in raw:
            decoded_run_id, encoded_path = raw.split("::", 1)
            return decoded_run_id, unquote(encoded_path)
        if ":" in raw and is_run_id(raw.split(":", 1)[0]):
            decoded_run_id, encoded_path = raw.split(":", 1)
            return decoded_run_id, unquote(encoded_path)
        if "/" in raw and is_run_id(raw.split("/", 1)[0]):
            decoded_run_id, artifact_path = raw.split("/", 1)
            return decoded_run_id, artifact_path
        return run_id or _current_run_id(), raw

    return (
        _safe_run_dir,
        _safe_run_artifact_path,
        _current_run_id,
        _artifact_run_dir,
        _artifact_items_for_run,
        _attach_bo_artifact_urls,
        _attach_lhs_artifact_urls,
        _parse_artifact_id,
    )
