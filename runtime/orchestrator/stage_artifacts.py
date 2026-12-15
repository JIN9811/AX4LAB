"""Collect stage artifacts and publish visualization references."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote
from orchestrator.state import Stage
from reporting.bo_visualization_artifacts import write_bo_visualization_artifacts
from orchestrator.runtime_payload import RUNTIME_ARTIFACT_COPY_LIMIT_BYTES


class StageArtifacts:
    @staticmethod
    def _safe_artifact_segment(value: str, fallback: str = "artifact") -> str:
        """Return a filesystem-safe path segment for run artifacts."""
        clean = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "").strip()).strip("._-")
        return clean[:120] or fallback

    def _runtime_artifact_dir(self, stage: Stage) -> Path:
        """Return the run-local directory used for materialized runtime evidence."""
        output_dir = self._run_dir() / "runtime" / self._safe_artifact_segment(stage.value, "stage")
        owner = getattr(self, "_runtime_evidence_execution", {})
        if owner.get("stage") == stage.value and owner.get("run_id") == self._state.run_id:
            manifest = (self._run_dir() / str(owner.get("manifest_path", ""))).resolve()
            if manifest.is_relative_to(self._run_dir()) and manifest.is_file():
                output_dir = manifest.parent / "derived"
        output_dir.mkdir(parents=True, exist_ok=True)
        return output_dir

    def _runtime_artifact_relpath(self, path: Path) -> str:
        """Return a run-relative artifact path for the Runtime IDE file API."""
        try:
            return path.resolve().relative_to(self._run_dir()).as_posix()
        except ValueError:
            return path.name

    def _write_stage_result_artifact(self, stage: Stage, agent_name: str, data: dict[str, Any]) -> dict[str, Any] | None:
        """Persist key stage result payloads so closed-loop runs have replayable evidence."""
        if stage not in {Stage.BO, Stage.ANALYSIS, Stage.VISION}:
            return None
        try:
            output_dir = self._runtime_artifact_dir(stage)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            safe_agent = self._safe_artifact_segment(agent_name, "agent")
            file_path = output_dir / f"{stamp}_{safe_agent}_result.json"
            file_path.write_text(json.dumps(data, indent=2, ensure_ascii=True, default=str), encoding="utf-8")
            return {
                "key": "runtime.result",
                "path": self._runtime_artifact_relpath(file_path),
                "name": file_path.name,
                "source": "closed_loop_stage_result",
                "stage": stage.value,
                "agent": agent_name,
            }
        except Exception as exc:
            return {
                "key": "runtime.result",
                "path": "",
                "name": "",
                "source": "closed_loop_stage_result",
                "stage": stage.value,
                "agent": agent_name,
                "error": f"{exc.__class__.__name__}: {exc}",
            }

    @staticmethod
    def _iter_runtime_file_candidates(value: Any, path: str = "result") -> list[tuple[str, str]]:
        """Return likely local file paths embedded in an agent result."""
        path_keys = {
            "path",
            "stl_path",
            "sliced_path",
            "gcode_path",
            "log_path",
            "dataset_path",
            "checkpoint_path",
            "input_path",
            "report_path",
            "contour_svg_path",
            "artifact_path",
            "result_file",
            "frame_path",
            "annotated_frame_path",
            "before_after_path",
            "detection_json_path",
            "mask_path",
        }
        candidates: list[tuple[str, str]] = []
        if isinstance(value, dict):
            for key, child in value.items():
                child_path = f"{path}.{key}" if path else str(key)
                if key in path_keys and isinstance(child, str) and child.strip():
                    candidates.append((child_path, child.strip()))
                candidates.extend(StageArtifacts._iter_runtime_file_candidates(child, child_path))
        elif isinstance(value, list):
            for index, child in enumerate(value):
                candidates.extend(StageArtifacts._iter_runtime_file_candidates(child, f"{path}[{index}]"))
        return candidates

    @staticmethod
    def _resolve_runtime_source_path(value: str) -> Path:
        """Resolve an artifact source path relative to the project root when needed."""
        source = Path(value).expanduser()
        if source.is_absolute():
            return source.resolve()
        return (Path(__file__).resolve().parent.parent / source).resolve()

    def _copy_runtime_file_artifact(self, *, stage: Stage, key: str, source_value: str) -> dict[str, Any] | None:
        """Copy a closed-loop produced file into the active run directory."""
        try:
            source = self._resolve_runtime_source_path(source_value)
            if not source.exists() or not source.is_file():
                return None
            output_dir = self._runtime_artifact_dir(stage)
            digest = hashlib.sha1(str(source).encode("utf-8")).hexdigest()[:10]
            safe_key = self._safe_artifact_segment(key.replace(".", "_").replace("[", "_").replace("]", ""), "file")
            target_name = f"{safe_key}_{digest}_{source.name}"
            target = output_dir / target_name
            size = source.stat().st_size
            try:
                source.relative_to(self._run_dir())
                already_in_run = True
            except ValueError:
                already_in_run = False
            if already_in_run:
                return None
            if size <= RUNTIME_ARTIFACT_COPY_LIMIT_BYTES:
                if source.resolve() != target.resolve():
                    shutil.copy2(source, target)
                copied = True
            else:
                target = output_dir / f"{target_name}.pointer.json"
                target.write_text(
                    json.dumps(
                        {
                            "source_path": str(source),
                            "source_size_bytes": size,
                            "reason": "source file exceeded runtime artifact copy limit",
                            "copy_limit_bytes": RUNTIME_ARTIFACT_COPY_LIMIT_BYTES,
                        },
                        indent=2,
                        ensure_ascii=True,
                    ),
                    encoding="utf-8",
                )
                copied = False
            return {
                "key": key,
                "path": self._runtime_artifact_relpath(target),
                "name": target.name,
                "source_path": str(source),
                "source_size_bytes": size,
                "copied": copied,
                "stage": stage.value,
            }
        except Exception as exc:
            return {
                "key": key,
                "path": "",
                "name": "",
                "source_path": source_value,
                "stage": stage.value,
                "error": f"{exc.__class__.__name__}: {exc}",
            }

    @staticmethod
    def _bo_strategies_from_result(result: dict[str, Any]) -> dict[str, Any]:
        """Extract benchmark strategy payloads from closed-loop BO result shapes."""
        if isinstance(result.get("strategies"), dict):
            return result["strategies"]
        benchmark = result.get("benchmark") if isinstance(result.get("benchmark"), dict) else {}
        if isinstance(benchmark.get("strategies"), dict):
            return benchmark["strategies"]
        bo_result = result.get("bo_result") if isinstance(result.get("bo_result"), dict) else {}
        benchmark = bo_result.get("benchmark") if isinstance(bo_result.get("benchmark"), dict) else {}
        if isinstance(benchmark.get("strategies"), dict):
            return benchmark["strategies"]
        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        bo_result = data.get("bo_result") if isinstance(data.get("bo_result"), dict) else {}
        benchmark = bo_result.get("benchmark") if isinstance(bo_result.get("benchmark"), dict) else {}
        if isinstance(benchmark.get("strategies"), dict):
            return benchmark["strategies"]
        return {}

    @staticmethod
    def _bo_visualization_from_result(result: dict[str, Any]) -> dict[str, Any]:
        """Extract the latest shared BO visualization from closed-loop result shapes."""
        direct = result.get("visualization")
        if isinstance(direct, dict):
            return direct
        bo_result = result.get("bo_result") if isinstance(result.get("bo_result"), dict) else {}
        if isinstance(bo_result.get("visualization"), dict):
            return bo_result["visualization"]
        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        bo_result = data.get("bo_result") if isinstance(data.get("bo_result"), dict) else {}
        if isinstance(bo_result.get("visualization"), dict):
            return bo_result["visualization"]
        strategies = StageArtifacts._bo_strategies_from_result(result)
        bo_payload = strategies.get("bo") if isinstance(strategies.get("bo"), dict) else {}
        trace = bo_payload.get("surrogate_trace") if isinstance(bo_payload.get("surrogate_trace"), list) else []
        for item in reversed(trace):
            if isinstance(item, dict) and isinstance(item.get("visualization"), dict):
                return item["visualization"]
        return {}

    def _write_bo_visualization_artifacts(self, stage: Stage, data: dict[str, Any]) -> list[dict[str, Any]]:
        """Publish the shared BO projection under the active closed-loop run."""
        visualization = self._bo_visualization_from_result(data)
        if not visualization:
            return []
        try:
            records = write_bo_visualization_artifacts(visualization, self._runtime_artifact_dir(stage))
            return [
                {
                    **record,
                    "key": f"runtime.bo_posterior.{Path(str(record['path'])).suffix.lstrip('.')}",
                    "path": self._runtime_artifact_relpath(Path(str(record["path"]))),
                    "stage": stage.value,
                }
                for record in records
            ]
        except Exception as exc:
            return [
                {
                    "key": "runtime.bo_posterior.warning",
                    "path": "",
                    "name": "",
                    "source": "bo_visualization.v1",
                    "stage": stage.value,
                    "error": f"{exc.__class__.__name__}: {exc}",
                }
            ]

    def _write_bo_progress_artifact(self, stage: Stage, data: dict[str, Any]) -> dict[str, Any] | None:
        """Write a compact BO progress/acquisition SVG for live closed-loop evidence."""
        strategies = self._bo_strategies_from_result(data)
        if not strategies:
            return None
        colors = ["#1d4ed8", "#047857", "#b45309", "#be123c"]
        width, height = 760, 360
        margin_left, margin_right, margin_top, margin_bottom = 70, 30, 48, 64
        plot_w = width - margin_left - margin_right
        plot_h = height - margin_top - margin_bottom
        series: list[tuple[str, list[tuple[float, float]]]] = []
        values: list[float] = []
        max_step = 1.0
        for name, payload in strategies.items():
            if not isinstance(payload, dict):
                continue
            points: list[tuple[float, float]] = []
            for item in payload.get("curve", []):
                if not isinstance(item, dict) or item.get("best_score") is None:
                    continue
                try:
                    step = float(item.get("step", len(points) + 1))
                    score = float(item["best_score"])
                except (TypeError, ValueError):
                    continue
                points.append((step, score))
                values.append(score)
                max_step = max(max_step, step)
            if points:
                series.append((str(name), points))
        if not series or not values:
            return None
        min_value = min(values)
        max_value = max(values)
        span = max(max_value - min_value, 1e-9)

        def sx(step: float) -> float:
            return margin_left + ((step - 1.0) / max(max_step - 1.0, 1.0)) * plot_w

        def sy(score: float) -> float:
            return margin_top + (1.0 - ((score - min_value) / span)) * plot_h

        paths: list[str] = []
        legends: list[str] = []
        for idx, (name, points) in enumerate(series):
            color = colors[idx % len(colors)]
            commands = " ".join(f"{'M' if point_idx == 0 else 'L'} {sx(step):.2f} {sy(score):.2f}" for point_idx, (step, score) in enumerate(points))
            circles = "\n".join(
                f'<circle cx="{sx(step):.2f}" cy="{sy(score):.2f}" r="4.2" fill="{color}" stroke="#ffffff" stroke-width="1.5"/>'
                for step, score in points
            )
            paths.append(f'<path d="{commands}" fill="none" stroke="{color}" stroke-width="2.8"/>\n{circles}')
            legends.append(
                f'<g transform="translate({margin_left + idx * 150}, 326)"><rect width="14" height="14" rx="3" fill="{color}"/>'
                f'<text x="22" y="12" font-family="Arial, sans-serif" font-size="13" fill="#334155">{name}</text></g>'
            )
        latest_trace = ""
        bo_payload = strategies.get("bo") if isinstance(strategies.get("bo"), dict) else {}
        surrogate = bo_payload.get("surrogate_trace") if isinstance(bo_payload.get("surrogate_trace"), list) else []
        if surrogate:
            last = surrogate[-1] if isinstance(surrogate[-1], dict) else {}
            selected = last.get("selected") if isinstance(last.get("selected"), dict) else {}
            latest_trace = (
                f"latest acquisition={last.get('acquisition', '')}, "
                f"selected={selected.get('candidate_id', '')}, "
                f"value={selected.get('acquisition_value', '')}"
            )
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">\n'
            '<rect width="100%" height="100%" fill="#ffffff"/>\n'
            '<text x="28" y="30" font-family="Arial, sans-serif" font-size="20" font-weight="700" fill="#0f172a">BO progress and acquisition trace</text>\n'
            f'<text x="28" y="52" font-family="Arial, sans-serif" font-size="13" fill="#475569">{latest_trace}</text>\n'
            f'<rect x="{margin_left}" y="{margin_top}" width="{plot_w}" height="{plot_h}" fill="#f8fafc" stroke="#cbd5e1"/>\n'
            f'<line x1="{margin_left}" y1="{margin_top + plot_h}" x2="{margin_left + plot_w}" y2="{margin_top + plot_h}" stroke="#334155"/>\n'
            f'<line x1="{margin_left}" y1="{margin_top}" x2="{margin_left}" y2="{margin_top + plot_h}" stroke="#334155"/>\n'
            f'<text x="{margin_left}" y="{height - 22}" font-family="Arial, sans-serif" font-size="12" fill="#475569">iteration</text>\n'
            f'<text x="18" y="{margin_top + 12}" font-family="Arial, sans-serif" font-size="12" fill="#475569">best score</text>\n'
            f'<text x="{margin_left - 54}" y="{margin_top + 8}" font-family="Arial, sans-serif" font-size="11" fill="#64748b">{max_value:.3f}</text>\n'
            f'<text x="{margin_left - 54}" y="{margin_top + plot_h}" font-family="Arial, sans-serif" font-size="11" fill="#64748b">{min_value:.3f}</text>\n'
            f"{''.join(paths)}\n{''.join(legends)}\n"
            "</svg>\n"
        )
        try:
            output_dir = self._runtime_artifact_dir(stage)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            file_path = output_dir / f"{stamp}_bo_progress.svg"
            file_path.write_text(svg, encoding="utf-8")
            return {
                "key": "runtime.bo_progress",
                "path": self._runtime_artifact_relpath(file_path),
                "name": file_path.name,
                "source": "closed_loop_bo_progress",
                "stage": stage.value,
            }
        except Exception as exc:
            return {
                "key": "runtime.bo_progress",
                "path": "",
                "name": "",
                "source": "closed_loop_bo_progress",
                "stage": stage.value,
                "error": f"{exc.__class__.__name__}: {exc}",
            }

    async def _register_runtime_artifacts_async(self, stage, agent_name, data):
        from utils.compute_pool import compute_async, compute_enabled, ensure_current
        self._runtime_evidence_execution = data.get("artifact_execution") or {}
        records = None
        visualization = self._bo_visualization_from_result(data) if stage == Stage.BO else None
        if compute_enabled() and visualization:
            identity = (self._state.run_id, self._state.experiment_id, self._state.loop_count)
            try:
                raw = await compute_async('bo.render', {'payload': visualization,
                    'output_dir': str(self._runtime_artifact_dir(stage))})
                records = [{**r, 'key': f"runtime.bo_posterior.{Path(str(r['path'])).suffix.lstrip('.')}",
                            'path': self._runtime_artifact_relpath(Path(str(r['path']))), 'stage': stage.value} for r in raw]
            except Exception as exc:
                records = [{'key': 'runtime.bo_posterior.warning', 'path': '', 'name': '',
                    'source': 'bo_visualization.v1', 'stage': stage.value, 'error': f'{type(exc).__name__}: {exc}'}]
            ensure_current(self._state, identity)
        return self._register_runtime_artifacts(stage, agent_name, data, bo_records=records)

    def _register_runtime_artifacts(self, stage: Stage, agent_name: str, data: dict[str, Any], *, bo_records=None) -> list[dict[str, Any]]:
        """Materialize closed-loop BO/CAE evidence under the active run directory."""
        self._runtime_evidence_execution = data.get("artifact_execution") or {}
        if stage not in {Stage.BO, Stage.ANALYSIS}:
            return []
        records: list[dict[str, Any]] = []
        result_record = self._write_stage_result_artifact(stage, agent_name, data)
        if result_record:
            records.append(result_record)
        if stage == Stage.BO:
            visualization_records = bo_records if bo_records is not None else self._write_bo_visualization_artifacts(stage, data)
            if visualization_records:
                records.extend(visualization_records)
                visualization = self._bo_visualization_from_result(data)
                if visualization:
                    artifact_urls = visualization.setdefault("artifacts", {})
                    if isinstance(artifact_urls, dict):
                        encoded_run_id = quote(str(self._state.run_id), safe="")
                        for record in visualization_records:
                            path = str(record.get("path") or "")
                            suffix = Path(path).suffix.lower().lstrip(".")
                            if path and suffix in {"png", "svg", "csv"}:
                                encoded_path = quote(path, safe="/")
                                artifact_urls[f"{suffix}_path"] = path
                                artifact_urls[f"{suffix}_url"] = (
                                    f"/api/runs/{encoded_run_id}/artifact-file/{encoded_path}"
                                )
            else:
                bo_plot = self._write_bo_progress_artifact(stage, data)
                if bo_plot:
                    records.append(bo_plot)
        seen_sources: set[str] = set()
        for key, source_path in self._iter_runtime_file_candidates(data):
            if source_path in seen_sources:
                continue
            seen_sources.add(source_path)
            record = self._copy_runtime_file_artifact(stage=stage, key=key, source_value=source_path)
            if record:
                records.append(record)
        if records:
            runtime_artifacts = self._state.run_metadata.setdefault("runtime_artifacts", [])
            if isinstance(runtime_artifacts, list):
                runtime_artifacts.extend(records)
        return records

    def _artifact_payloads(self, stage: Stage, data: dict[str, Any]) -> list[dict[str, Any]]:
        """Extract artifact-like payloads from agent outputs for Runtime IDE lineage."""
        artifacts: list[dict[str, Any]] = []
        seen_objects: set[int] = set()
        seen_references: set[tuple] = set()

        def _walk(value: Any, path: str) -> None:
            if isinstance(value, (dict, list)):
                if id(value) in seen_objects:
                    return
                seen_objects.add(id(value))
            if isinstance(value, dict):
                references = {key: child for key, child in value.items()
                    if isinstance(child, str) and child
                    and (key in {"path", "url"} or key.endswith(("_path", "_url")))}
                signature = tuple(sorted(references.items()))
                if signature and signature not in seen_references:
                    seen_references.add(signature)
                    # Full evidence is retained in the stage-result artifact.
                    # Live aliases carry only references/scalars, not nested
                    # historical evidence copied into each handoff decision.
                    summary = {key: child for key, child in value.items()
                               if child is None or isinstance(child, (str, int, float, bool))}
                    artifacts.append({"stage": stage.value, "key": path, "value": summary})
                for key, child in value.items():
                    _walk(child, f"{path}.{key}" if path else str(key))
            elif isinstance(value, list):
                for index, child in enumerate(value):
                    _walk(child, f"{path}[{index}]")

        _walk(data, "result")
        return artifacts

    async def _emit_artifact_events(
        self,
        stage: Stage,
        agent_name: str,
        data: dict[str, Any],
        *,
        registered_artifacts: list[dict[str, Any]] | None = None,
    ) -> None:
        """Emit artifact.created aliases without changing agent result payload shape."""
        artifacts = (
            registered_artifacts
            if registered_artifacts is not None
            else await self._register_runtime_artifacts_async(stage, agent_name, data)
        )
        for artifact in artifacts:
            if not artifact.get("path"):
                continue
            await self._emit(
                event_type="artifact.created",
                message=f"{agent_name} runtime artifact file: {artifact['path']}",
                payload={"agent": agent_name, "node_id": stage.value, "status": "done", "artifact": artifact},
            )
        for artifact in self._artifact_payloads(stage, data):
            await self._emit(
                event_type="artifact.created",
                message=f"{agent_name} artifact created: {artifact['key']}",
                payload={"agent": agent_name, "node_id": stage.value, "status": "done", "artifact": artifact},
            )
