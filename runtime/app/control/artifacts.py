"""Publish workspace artifacts and BO visualization evidence."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from orchestrator.langgraph_runtime import compact_runtime_payload
from orchestrator.state import Stage
from utils.ids import make_event_id
from reporting.bo_visualization_artifacts import write_bo_visualization_artifacts
from reporting.lhs_design_visualization_artifacts import write_lhs_design_visualization_artifacts
from utils.runtime_paths import current_paths
from app.control.contracts import WORKSPACE_ARTIFACT_COPY_LIMIT_BYTES


class WorkspaceArtifacts:
    @staticmethod
    def _safe_workspace_artifact_segment(value: str, fallback: str = "artifact") -> str:
        """Return a filesystem-safe path segment for workspace artifacts."""
        clean = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "").strip()).strip("._-")
        return clean[:120] or fallback

    def _workspace_artifact_dir(self, workspace: str) -> Path:
        """Return the run-local directory used for dedicated workspace artifacts."""
        safe_workspace = self._safe_workspace_artifact_segment(workspace, "workspace")
        output_dir = self._logger_bundle.run_dir / "workspace" / safe_workspace
        output_dir.mkdir(parents=True, exist_ok=True)
        return output_dir

    def _workspace_artifact_relpath(self, path: Path) -> str:
        """Return a run-relative artifact path for Runtime IDE file APIs."""
        try:
            return path.resolve().relative_to(self._logger_bundle.run_dir.resolve()).as_posix()
        except ValueError:
            return path.name

    def _write_workspace_result_artifact(self, *, workspace: str, tool: str, result: dict[str, Any]) -> dict[str, Any] | None:
        """Persist the raw workspace result as a run artifact for replay/debug evidence."""
        try:
            output_dir = self._workspace_artifact_dir(workspace)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            safe_tool = self._safe_workspace_artifact_segment(tool.replace(".", "_"), "tool")
            path = output_dir / f"{stamp}_{safe_tool}_result.json"
            path.write_text(json.dumps(result, indent=2, ensure_ascii=True, default=str), encoding="utf-8")
            return {
                "key": "workspace.result",
                "path": self._workspace_artifact_relpath(path),
                "name": path.name,
                "source": "workspace_result",
                "workspace": workspace,
                "tool": tool,
            }
        except Exception as exc:
            return {
                "key": "workspace.result",
                "path": "",
                "name": "",
                "source": "workspace_result",
                "workspace": workspace,
                "tool": tool,
                "error": f"{exc.__class__.__name__}: {exc}",
            }

    @staticmethod
    def _iter_workspace_file_candidates(value: Any, path: str = "result") -> list[tuple[str, str]]:
        """Return likely local file paths embedded in a workspace result."""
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
        }
        candidates: list[tuple[str, str]] = []
        if isinstance(value, dict):
            for key, child in value.items():
                child_path = f"{path}.{key}" if path else str(key)
                if key in path_keys and isinstance(child, str) and child.strip():
                    candidates.append((child_path, child.strip()))
                candidates.extend(WorkspaceArtifacts._iter_workspace_file_candidates(child, child_path))
        elif isinstance(value, list):
            for index, child in enumerate(value):
                candidates.extend(WorkspaceArtifacts._iter_workspace_file_candidates(child, f"{path}[{index}]"))
        return candidates

    def _resolve_workspace_source_path(self, value: str) -> Path:
        """Resolve an artifact source path relative to the project root when needed."""
        source = Path(value).expanduser()
        if source.is_absolute():
            return source.resolve()
        return ((self._deps.paths or current_paths()).repository_root / source).resolve()

    def _copy_workspace_file_artifact(self, *, workspace: str, key: str, source_value: str) -> dict[str, Any] | None:
        """Copy a workspace-produced file into the current run directory, or store a pointer for large files."""
        try:
            source = self._resolve_workspace_source_path(source_value)
            if not source.exists() or not source.is_file():
                return None
            output_dir = self._workspace_artifact_dir(workspace)
            digest = hashlib.sha1(str(source).encode("utf-8")).hexdigest()[:10]
            safe_key = self._safe_workspace_artifact_segment(key.replace(".", "_").replace("[", "_").replace("]", ""), "file")
            target_name = f"{safe_key}_{digest}_{source.name}"
            target = output_dir / target_name
            size = source.stat().st_size
            if size <= WORKSPACE_ARTIFACT_COPY_LIMIT_BYTES:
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
                            "reason": "source file exceeded workspace artifact copy limit",
                            "copy_limit_bytes": WORKSPACE_ARTIFACT_COPY_LIMIT_BYTES,
                        },
                        indent=2,
                        ensure_ascii=True,
                    ),
                    encoding="utf-8",
                )
                copied = False
            return {
                "key": key,
                "path": self._workspace_artifact_relpath(target),
                "name": target.name,
                "source_path": str(source),
                "source_size_bytes": size,
                "copied": copied,
                "workspace": workspace,
            }
        except Exception as exc:
            return {
                "key": key,
                "path": "",
                "name": "",
                "source_path": source_value,
                "workspace": workspace,
                "error": f"{exc.__class__.__name__}: {exc}",
            }

    @staticmethod
    def _bo_strategies_from_result(result: dict[str, Any]) -> dict[str, Any]:
        """Extract benchmark strategy payloads from BO workspace result shapes."""
        if isinstance(result.get("strategies"), dict):
            return result["strategies"]
        benchmark = result.get("benchmark") if isinstance(result.get("benchmark"), dict) else {}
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
        """Extract the latest shared BO visualization from supported result shapes."""
        direct = result.get("visualization")
        if isinstance(direct, dict):
            return direct
        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        bo_result = data.get("bo_result") if isinstance(data.get("bo_result"), dict) else {}
        if isinstance(bo_result.get("visualization"), dict):
            return bo_result["visualization"]
        strategies = WorkspaceArtifacts._bo_strategies_from_result(result)
        bo_payload = strategies.get("bo") if isinstance(strategies.get("bo"), dict) else {}
        trace = bo_payload.get("surrogate_trace") if isinstance(bo_payload.get("surrogate_trace"), list) else []
        for item in reversed(trace):
            if isinstance(item, dict) and isinstance(item.get("visualization"), dict):
                return item["visualization"]
        return {}

    @staticmethod
    def _lhs_visualization_from_result(result: dict[str, Any]) -> dict[str, Any]:
        """Extract the latest dedicated LHS design visualization."""
        direct = result.get("lhs_visualization")
        if isinstance(direct, dict):
            return direct
        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        bo_result = data.get("bo_result") if isinstance(data.get("bo_result"), dict) else {}
        if isinstance(bo_result.get("lhs_visualization"), dict):
            return bo_result["lhs_visualization"]
        strategies = WorkspaceArtifacts._bo_strategies_from_result(result)
        bo_payload = strategies.get("bo") if isinstance(strategies.get("bo"), dict) else {}
        trace = bo_payload.get("surrogate_trace") if isinstance(bo_payload.get("surrogate_trace"), list) else []
        for item in reversed(trace):
            if isinstance(item, dict) and isinstance(item.get("lhs_visualization"), dict):
                return item["lhs_visualization"]
        return {}

    def _write_lhs_visualization_artifacts(self, *, workspace: str, result: dict[str, Any]) -> list[dict[str, Any]]:
        """Write the initial-design figure independently from BO posterior artifacts."""
        visualization = self._lhs_visualization_from_result(result)
        if not visualization:
            return []
        from experiments.lhs_progress import project_design_progress
        visualization = project_design_progress(visualization, self._state.run_metadata)
        try:
            output_dir = self._workspace_artifact_dir(workspace)
            records = write_lhs_design_visualization_artifacts(visualization, output_dir)
            return [
                {
                    **record,
                    "key": f"workspace.lhs_design.{Path(str(record['path'])).suffix.lstrip('.')}",
                    "path": self._workspace_artifact_relpath(Path(str(record["path"]))),
                    "workspace": workspace,
                }
                for record in records
            ]
        except Exception as exc:
            return [
                {
                    "key": "workspace.lhs_design.warning",
                    "path": "",
                    "name": "",
                    "source": "lhs_design_visualization.v1",
                    "workspace": workspace,
                    "error": f"{exc.__class__.__name__}: {exc}",
                }
            ]

    def _write_bo_visualization_artifacts(self, *, workspace: str, result: dict[str, Any]) -> list[dict[str, Any]]:
        """Write publication artifacts without allowing rendering to fail BO execution."""
        visualization = self._bo_visualization_from_result(result)
        if not visualization:
            return []
        try:
            output_dir = self._workspace_artifact_dir(workspace)
            records = write_bo_visualization_artifacts(visualization, output_dir)
            return [
                {
                    **record,
                    "key": f"workspace.bo_posterior.{Path(str(record['path'])).suffix.lstrip('.')}",
                    "path": self._workspace_artifact_relpath(Path(str(record["path"]))),
                    "workspace": workspace,
                }
                for record in records
            ]
        except Exception as exc:
            return [
                {
                    "key": "workspace.bo_posterior.warning",
                    "path": "",
                    "name": "",
                    "source": "bo_visualization.v1",
                    "workspace": workspace,
                    "error": f"{exc.__class__.__name__}: {exc}",
                }
            ]

    def _write_bo_plot_artifact(self, *, workspace: str, result: dict[str, Any]) -> dict[str, Any] | None:
        """Write a compact BO progress/acquisition SVG for Runtime IDE artifact lineage."""
        strategies = self._bo_strategies_from_result(result)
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
            output_dir = self._workspace_artifact_dir(workspace)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            path = output_dir / f"{stamp}_bo_progress.svg"
            path.write_text(svg, encoding="utf-8")
            return {
                "key": "workspace.bo_plot",
                "path": self._workspace_artifact_relpath(path),
                "name": path.name,
                "source": "bo_workspace_plot",
                "workspace": workspace,
            }
        except Exception as exc:
            return {
                "key": "workspace.bo_plot",
                "path": "",
                "name": "",
                "source": "bo_workspace_plot",
                "workspace": workspace,
                "error": f"{exc.__class__.__name__}: {exc}",
            }

    async def _register_workspace_artifacts_async(self, *, workspace, tool, result):
        from utils.compute_pool import compute_async, compute_enabled, ensure_current
        records = None
        visualization = self._bo_visualization_from_result(result) if workspace == 'bo' else None
        if compute_enabled() and visualization:
            identity = (self._state.run_id, self._state.experiment_id, self._state.loop_count)
            try:
                raw = await compute_async('bo.render', {'payload': visualization,
                    'output_dir': str(self._workspace_artifact_dir(workspace))})
                records = [{**r, 'key': f"workspace.bo_posterior.{Path(str(r['path'])).suffix.lstrip('.')}",
                    'path': self._workspace_artifact_relpath(Path(str(r['path']))), 'workspace': workspace} for r in raw]
            except Exception as exc:
                records = [{'key': 'workspace.bo_posterior.warning', 'path': '', 'name': '',
                    'source': 'bo_visualization.v1', 'workspace': workspace, 'error': f'{type(exc).__name__}: {exc}'}]
            ensure_current(self._state, identity)
        return self._register_workspace_artifacts(workspace=workspace, tool=tool, result=result, bo_records=records)

    def _register_workspace_artifacts(self, *, workspace: str, tool: str, result: dict[str, Any], bo_records=None) -> list[dict[str, Any]]:
        """Materialize workspace evidence under the active run directory."""
        records: list[dict[str, Any]] = []
        result_record = self._write_workspace_result_artifact(workspace=workspace, tool=tool, result=result)
        if result_record:
            records.append(result_record)
        if workspace == "bo":
            lhs_visualization = self._lhs_visualization_from_result(result)
            if lhs_visualization:
                records.extend(self._write_lhs_visualization_artifacts(workspace=workspace, result=result))
            bo_visualization = self._bo_visualization_from_result(result)
            if bo_visualization:
                records.extend(bo_records if bo_records is not None else self._write_bo_visualization_artifacts(workspace=workspace, result=result))
            else:
                bo_plot = self._write_bo_plot_artifact(workspace=workspace, result=result)
                if bo_plot:
                    records.append(bo_plot)
        seen_sources: set[str] = set()
        for key, value in self._iter_workspace_file_candidates(result):
            source_path = str(value)
            if source_path in seen_sources:
                continue
            seen_sources.add(source_path)
            record = self._copy_workspace_file_artifact(workspace=workspace, key=key, source_value=source_path)
            if record:
                records.append(record)
        return records

    async def emit_workspace_result(
        self,
        *,
        workspace: str,
        tool: str,
        result: dict[str, Any],
        stage: Stage | None = None,
        module_id: str = "",
        agent: str = "",
        workflow: str = "",
        node_event: bool = False,
        event_type: str = "workspace_tool_result",
        mirror_live_message: bool | None = None,
    ) -> None:
        """Broadcast dedicated workspace actions using the Runtime IDE event schema."""
        if not isinstance(result, dict):
            return
        if mirror_live_message is None:
            mirror_live_message = event_type != "workspace_monitor_snapshot"
        ok = bool(result.get("ok", False))
        status = str(result.get("status") or ("done" if ok else "error"))
        node_id = stage.value if isinstance(stage, Stage) else workspace
        resolved_module = module_id or node_id
        module_runtime = {
            "module_id": resolved_module,
            "handler": f"agent.{agent}" if agent else "",
            "workspace": workspace,
            "workflow": workflow or str(result.get("workflow") or result.get("tool") or tool),
            "tool": tool,
            "direct_workspace_api": True,
        }
        base_payload = {
            "workspace": workspace,
            "tool": tool,
            "workflow": workflow or result.get("workflow", ""),
            "result": result,
            "node_id": node_id,
            "module_id": resolved_module,
            "agent": agent,
            "status": status,
            "module_runtime": module_runtime,
        }
        if workspace == "printer" and event_type == "workspace_monitor_snapshot":
            base_payload["monitor_snapshot"] = {
                key: compact_runtime_payload(result.get(key))
                for key in (
                    "ok",
                    "tool",
                    "status",
                    "mode",
                    "provider",
                    "selected_printer",
                    "device_screen",
                    "preprint_gate",
                    "operator_actions",
                    "live_gates",
                    "auto_ejection",
                )
                if key in result
            }
        transient_printer_monitor = (
            workspace == "printer"
            and event_type == "workspace_monitor_snapshot"
            and self._is_transient_printer_communication_issue(result)
        )
        if workspace == 'printer' and tool == 'printer.status':
            from utils.hardware_alert_lifecycle import reconcile
            for resolution in reconcile(self._state, result):
                self._append_guardian_event(resolution)
        hardware_alert = None if transient_printer_monitor else self._hardware_alert_for_result(
            workspace=workspace,
            tool=tool,
            result=result,
            stage=stage,
            agent=agent,
            workflow=workflow,
            status=status,
        )
        if hardware_alert:
            result["hardware_alert"] = hardware_alert
            base_payload["hardware_alert"] = hardware_alert
            self._record_hardware_alert(hardware_alert)
        registered_artifacts = (
            []
            if event_type == "workspace_monitor_snapshot"
            else await self._register_workspace_artifacts_async(workspace=workspace, tool=tool, result=result)
        )
        if registered_artifacts:
            base_payload["runtime_artifacts"] = registered_artifacts
        level = "INFO" if ok else "WARNING" if transient_printer_monitor else "ERROR"
        severity = level.lower()
        runtime_type = "tool.completed" if ok else "tool.warning" if transient_printer_monitor else "tool.failed"
        await self._broadcast_controller_event(
            {
                "event_id": make_event_id(),
                "run_id": self._state.run_id,
                "experiment_id": self._state.experiment_id,
                "event_type": event_type,
                "type": runtime_type,
                "severity": severity,
                "level": level,
                "ts": datetime.now(timezone.utc).isoformat(),
                "graph_id": self._active_graph_id,
                "node_id": node_id,
                "module_id": resolved_module,
                "agent": agent,
                "status": status,
                "message": f"{workspace} workspace {tool} {status}",
                "payload": base_payload,
                "state": self._state.model_dump(mode="json"),
            }
        )
        if hardware_alert:
            alert_level = "ERROR" if hardware_alert.get("severity") in {"blocking", "critical"} else "WARNING"
            await self._broadcast_controller_event(
                {
                    "event_id": make_event_id(),
                    "run_id": self._state.run_id,
                    "experiment_id": self._state.experiment_id,
                    "event_type": "hardware.alert",
                    "type": "hardware.alert",
                    "severity": str(hardware_alert.get("severity") or "warning"),
                    "level": alert_level,
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "graph_id": self._active_graph_id,
                    "node_id": node_id,
                    "module_id": resolved_module,
                    "agent": agent,
                    "status": status,
                    "message": str(hardware_alert.get("message") or hardware_alert.get("failure_code") or "hardware alert"),
                    "payload": {**base_payload, "hardware_alert": hardware_alert},
                    "state": self._state.model_dump(mode="json"),
                }
            )
        if node_event:
            await self._broadcast_controller_event(
                {
                    "event_id": make_event_id(),
                    "run_id": self._state.run_id,
                    "experiment_id": self._state.experiment_id,
                    "event_type": "workspace_node_result",
                    "type": "node.completed" if ok else "node.failed",
                    "severity": severity,
                    "level": level,
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "graph_id": self._active_graph_id,
                    "node_id": node_id,
                    "module_id": resolved_module,
                    "agent": agent,
                    "status": status,
                    "message": f"{agent or workspace} workspace node {status}",
                    "payload": base_payload,
                    "state": self._state.model_dump(mode="json"),
                }
            )
        for artifact in registered_artifacts:
            if not artifact.get("path"):
                continue
            await self._broadcast_controller_event(
                {
                    "event_id": make_event_id(),
                    "run_id": self._state.run_id,
                    "experiment_id": self._state.experiment_id,
                    "event_type": "workspace_artifact_file_created",
                    "type": "artifact.created",
                    "severity": "info",
                    "level": "INFO",
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "graph_id": self._active_graph_id,
                    "node_id": node_id,
                    "module_id": resolved_module,
                    "agent": agent,
                    "status": "done",
                    "message": f"{workspace} workspace artifact file: {artifact['path']}",
                    "payload": {**base_payload, "artifact": artifact},
                    "state": self._state.model_dump(mode="json"),
                }
            )
        artifact_payloads = [] if event_type == "workspace_monitor_snapshot" else self._workspace_artifact_payloads(result)
        for artifact in artifact_payloads:
            await self._broadcast_controller_event(
                {
                    "event_id": make_event_id(),
                    "run_id": self._state.run_id,
                    "experiment_id": self._state.experiment_id,
                    "event_type": "workspace_artifact_created",
                    "type": "artifact.created",
                    "severity": "info",
                    "level": "INFO",
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "graph_id": self._active_graph_id,
                    "node_id": node_id,
                    "module_id": resolved_module,
                    "agent": agent,
                    "status": "done",
                    "message": f"{workspace} workspace artifact: {artifact['key']}",
                    "payload": {**base_payload, "artifact": artifact},
                    "state": self._state.model_dump(mode="json"),
                }
            )
        if workspace == "printer" and "autoejection" in tool and mirror_live_message:
            await self._append_printer_workspace_live_message(
                tool=tool,
                result=result,
                status=status,
                ok=ok,
            )
        events = self._state.run_metadata.setdefault("workspace_runtime_events", [])
        if isinstance(events, list):
            events.append(
                {
                    "workspace": workspace,
                    "tool": tool,
                    "node_id": node_id,
                    "module_id": resolved_module,
                    "agent": agent,
                    "status": status,
                    "ts": datetime.now(timezone.utc).isoformat(),
                }
            )
            del events[:-50]

    def _printer_workspace_live_specimen_payload(
        self,
        *,
        tool: str,
        result: dict[str, Any],
        status: str,
    ) -> dict[str, Any]:
        """Shape direct 3D workspace results like Specimen Agent runtime evidence."""
        selected_printer = result.get("selected_printer") if isinstance(result.get("selected_printer"), dict) else {}
        autoejection = result.get("autoejection") if isinstance(result.get("autoejection"), dict) else {}
        standalone_artifact = (
            result.get("standalone_artifact")
            if isinstance(result.get("standalone_artifact"), dict)
            else {}
        )
        handoff = (
            result.get("autoejection_handoff")
            if isinstance(result.get("autoejection_handoff"), dict)
            else result.get("handoff")
            if isinstance(result.get("handoff"), dict)
            else {}
        )
        if not handoff:
            handoff = {
                "schema": "printer_autoejection_direct_gcode.v1",
                "status": status,
                "provider": result.get("provider") or autoejection.get("provider"),
                "next_tool": "printer.bambu.mqtt_gcode_line" if result.get("published") else tool,
                "motion_started": bool(result.get("motion_started")),
                "requires_guardian_approval": False,
                "requires_operator_confirmation": False,
            }
        return {
            "specimen_id": result.get("specimen_id")
            or standalone_artifact.get("specimen_id")
            or standalone_artifact.get("id")
            or "post-print-autoejection",
            "printer_prepare_status": status,
            "printer_mode": result.get("mode") or "workspace_api",
            "printer_path": result.get("provider") or selected_printer.get("provider") or "selected_printer",
            "selected_printer": selected_printer,
            "tool_result": result,
            "autoejection": {
                **autoejection,
                "status": status,
                "requested": True,
                "method": result.get("provider") or autoejection.get("provider") or "printer_bridge",
            },
            "autoejection_handoff": handoff,
            "ejection_result": {
                "status": status,
                "failure_code": result.get("failure_code", ""),
                "method": result.get("provider") or autoejection.get("provider") or "printer_bridge",
                "resolved": bool(result.get("motion_started") or result.get("published")),
                "attempts": 1 if result.get("requested_start_immediately") else 0,
            },
            "printer": {
                "provider": result.get("provider") or selected_printer.get("provider"),
                "state": status,
                "status": status,
            },
            "step_trace": result.get("step_trace") if isinstance(result.get("step_trace"), list) else [],
        }

    def _format_printer_workspace_live_message(
        self,
        *,
        tool: str,
        result: dict[str, Any],
        status: str,
    ) -> str:
        """Return an operator-facing Live GUI summary for direct printer workspace actions."""
        selected_printer = result.get("selected_printer") if isinstance(result.get("selected_printer"), dict) else {}
        autoejection = result.get("autoejection") if isinstance(result.get("autoejection"), dict) else {}
        artifact = result.get("standalone_artifact") if isinstance(result.get("standalone_artifact"), dict) else {}
        lines = [
            "Specimen Making Agent가 3DP bridge의 autoejection 결과를 Live GUI에 반영했습니다.",
            "",
            "Post-print automation result:",
            f"- tool: {self._runtime_value(tool)}",
            f"- status: {self._runtime_value(status)}",
            f"- provider: {self._runtime_value(result.get('provider') or autoejection.get('provider'))}",
            f"- selected_printer: {self._runtime_value(selected_printer.get('label') or selected_printer.get('profile_id'))}",
            f"- motion_started: {self._runtime_value(result.get('motion_started'))}",
            f"- published: {self._runtime_value(result.get('published'))}",
            f"- failure_code: {self._runtime_value(result.get('failure_code'), 'none')}",
            f"- artifact: {self._runtime_value(artifact.get('patched_artifact_path') or artifact.get('artifact_path'))}",
            "",
            "적용 중인 단계:",
            *self._runtime_step_lines(result.get("step_trace")),
        ]
        return "\n".join(lines)

    async def _append_printer_workspace_live_message(
        self,
        *,
        tool: str,
        result: dict[str, Any],
        status: str,
        ok: bool,
    ) -> None:
        """Mirror direct printer workspace actions into the Live GUI conversation."""
        specimen_payload = self._printer_workspace_live_specimen_payload(
            tool=tool,
            result=result,
            status=status,
        )
        await self._append_planning_message(
            {
                "role": "printer_ai",
                "content": self._format_printer_workspace_live_message(
                    tool=tool,
                    result=result,
                    status=status,
                ),
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "model": "specimen_agent",
                "ok": ok,
                "specimen": specimen_payload,
                "render_artifacts": False,
            },
            event_type="planning_printer_workspace_result",
            message=f"SpecimenMakingAgent printer workspace {tool} {status}.",
            level="INFO" if ok else "ERROR",
        )

    async def emit_lerobot_result(self, result: dict[str, Any]) -> None:
        """Broadcast a LeRobot GUI/tool result and stream its steps into Live GUI when active."""
        if not isinstance(result, dict):
            return
        tool = str(result.get("tool") or "lerobot")
        status = str(result.get("status") or ("ok" if result.get("ok") else "failed"))
        await self.emit_workspace_result(
            workspace="lerobot",
            tool=tool,
            result=result,
            stage=Stage.MANIPULATION,
            module_id="manipulation",
            agent="manipulation_agent",
            workflow=str(result.get("workflow") or tool),
            node_event=tool.startswith("manipulation_agent."),
            event_type="lerobot_step",
        )
        for item in result.get("step_trace", []):
            if not isinstance(item, dict):
                continue
            await self._on_tool_event(
                {
                    "tool": tool,
                    "profile_id": result.get("profile_id", ""),
                    "session_id": result.get("session_id", ""),
                    "mode": result.get("mode", ""),
                    "step": item.get("step", "STEP"),
                    "status": item.get("status", status),
                    "detail": item.get("detail", ""),
                }
            )
