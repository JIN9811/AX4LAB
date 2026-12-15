"""Publish BO and initial sampling views for the selected run."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from experiments.bo_visualization import validate_bo_visualization
from experiments.lhs_design_visualization import (
    build_lhs_design_visualization,
    validate_lhs_design_visualization,
)


class PlanningVisualization:
    async def emit_bo_visualization(
        self,
        visualization: dict[str, Any],
        *,
        source: str,
        force_event: bool = False,
    ) -> dict[str, Any]:
        """Persist and stream one monotonic BO visualization projection."""
        normalized = dict(validate_bo_visualization(visualization))
        run_id = str(normalized.get("run_id") or self._state.run_id)
        normalized["run_id"] = run_id
        step = int(normalized.get("step") or 0)
        metadata = self._state.run_metadata
        latest = metadata.get("bo_visualization") if isinstance(metadata.get("bo_visualization"), dict) else {}
        latest_run_id = str(latest.get("run_id") or "")
        latest_step = int(latest.get("step") or 0)
        if latest_run_id == run_id and latest_step > step:
            return {"emitted": False, "reason": "duplicate_or_older_step", "run_id": run_id, "step": step}

        duplicate = latest_run_id == run_id and latest_step == step
        if duplicate and not force_event:
            return {"emitted": False, "reason": "duplicate_or_older_step", "run_id": run_id, "step": step}

        if not duplicate:
            metadata["bo_visualization"] = normalized
            steps = metadata.setdefault("bo_visualization_steps", [])
            if not isinstance(steps, list):
                steps = []
                metadata["bo_visualization_steps"] = steps
            steps.append(
                {
                    "run_id": run_id,
                    "step": step,
                    "selected_parameter": str((normalized.get("view") or {}).get("selected_parameter") or ""),
                    "generated_at": str(normalized.get("generated_at") or ""),
                }
            )
            metadata["bo_visualization_steps"] = steps[-80:]
        event = await self.emit_runtime_event(
            event_type="bo.visualization.updated",
            message=f"BO visualization step {step} updated",
            run_id=run_id,
            payload={
                "agent": "bo",
                "node_id": "bo",
                "module_id": "bo",
                "status": "done",
                "source": source,
                "run_id": run_id,
                "step": step,
                "visualization": normalized,
            },
        )
        return {"emitted": True, "run_id": run_id, "step": step, "event": event}

    async def _publish_initial_lhs_visualization(self) -> None:
        """Expose the actual DSN input, without waiting for a BO measurement/result."""
        metadata = self._state.run_metadata
        contract = metadata.get("orchestrator_design_contract") or {}
        initial = contract.get("initial_design") or {}
        if not initial.get("points") or not contract.get("parameter_space"):
            return
        completed = sum(point.get("status") == "measured" for point in initial["points"])
        step = int(initial.get("index") or initial.get("next_index") or completed + 1)
        latest = metadata.get("lhs_visualization") or {}
        if latest.get("run_id") == self._state.run_id and int(latest.get("step") or 0) > step:
            return
        visualization = build_lhs_design_visualization(
            run_id=self._state.run_id, parameter_space=contract["parameter_space"],
            trace={"step": step, "initial_design": {**initial, "completed": completed}},
        )
        await self.emit_lhs_visualization(visualization, source="orchestrator_design_contract")

    async def emit_lhs_visualization(self, visualization: dict[str, Any], *, source: str) -> dict[str, Any]:
        async with self._lhs_publication_lock:
            return await self._emit_lhs_visualization_locked(visualization, source=source)

    async def _emit_lhs_visualization_locked(self, visualization: dict[str, Any], *, source: str) -> dict[str, Any]:
        """Persist and stream one monotonic initial-design visualization."""
        from experiments.lhs_progress import project_design_progress, progress_fingerprint
        try:
            normalized = project_design_progress(dict(validate_lhs_design_visualization(visualization)), self._state.run_metadata)
        except (TypeError, ValueError) as exc:
            # Event summaries may contain depth-limit markers, not a complete
            # figure contract. Keep the last valid plot and report the display
            # fault without turning it into a failed experiment/agent retry.
            await self._emit_control_event("lhs.visualization.rejected",
                "Incomplete LHS visualization notification; last valid figure retained",
                {"source": source, "status": "warning", "error": str(exc)}, level="WARNING")
            return {"emitted": False, "reason": "invalid_visualization", "error": str(exc)}
        run_id = str(normalized.get("run_id") or self._state.run_id)
        normalized["run_id"] = run_id
        if run_id != self._state.run_id:
            return {"emitted": False, "reason": "stale_run"}
        step = int(normalized.get("step") or 0)
        metadata = self._state.run_metadata
        latest = metadata.get("lhs_visualization") if isinstance(metadata.get("lhs_visualization"), dict) else {}
        latest_run_id = str(latest.get("run_id") or "")
        latest_step = int(latest.get("step") or 0)
        if latest_run_id == run_id and (latest_step > step or (
                latest_step == step and progress_fingerprint(latest) == progress_fingerprint(normalized)
                and (latest.get("artifacts") or {}).get("png_url"))):
            return {"emitted": False, "reason": "duplicate_or_older_step", "run_id": run_id, "step": step}
        normalized["revision"] = int(latest.get("revision") or 0) + 1
        records = await asyncio.to_thread(self._write_lhs_visualization_artifacts,
                                         workspace="bo", result={"lhs_visualization": normalized})
        if run_id != self._state.run_id or metadata is not self._state.run_metadata:
            return {"emitted": False, "reason": "stale_run"}
        stamp = progress_fingerprint(normalized)
        normalized["artifacts"] = {
            f"{Path(record['path']).suffix.lstrip('.')}_url":
                f"/api/runs/{run_id}/artifact-file/{record['path']}?v={stamp}"
            for record in records if record.get("path") and not record.get("error")
        }
        metadata["lhs_visualization"] = normalized
        steps = metadata.setdefault("lhs_visualization_steps", [])
        if not isinstance(steps, list):
            steps = []
            metadata["lhs_visualization_steps"] = steps
        steps.append(
            {
                "run_id": run_id,
                "step": step,
                "completed": int((normalized.get("initial_design") or {}).get("completed") or 0),
                "generated_at": str(normalized.get("generated_at") or ""),
            }
        )
        metadata["lhs_visualization_steps"] = steps[-80:]
        event = await self.emit_runtime_event(
            event_type="lhs.visualization.updated",
            message=f"LHS design visualization step {step} updated",
            run_id=run_id,
            payload={
                "agent": "design",
                "node_id": "design",
                "module_id": "design",
                "status": "done",
                "source": source,
                "run_id": run_id,
                "step": step,
                "visualization": normalized,
            },
        )
        return {"emitted": True, "run_id": run_id, "step": step, "event": event}
