"""Read-only workcell timing for the Live timeline. Never used by dispatch."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path

from orchestrator.state import Stage


def latest_comparison(memory_root: Path) -> dict | None:
    """Only the published timing summary is visible to the Live client."""
    path = memory_root / "workcell_timing" / "summary.json"
    try:
        with path.open("rb") as stream:
            raw = stream.read(1_000_001)
        if len(raw) > 1_000_000:
            return None
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get("schema") != "ax4lab.workcell_timing.v1":
            return None
        summary = {key: data[key] for key in ("schema", "samples", "representative", "print_s", "test_s",
                                             "stats", "example", "measurements", "recorded_at")}
        if isinstance(data.get("measured"), dict):
            summary["measured"] = data["measured"]
        study = path.with_name("adaptive.json")
        try:
            with study.open("rb") as handle:
                raw = handle.read(500_001)
            adaptive = json.loads(raw) if len(raw) <= 500_000 else None
            if (isinstance(adaptive, dict) and adaptive.get("schema") == "ax4lab.adaptive_study.v1"
                    and adaptive.get("source") == data.get("source")):
                summary["adaptive"] = adaptive
        except (OSError, ValueError):
            pass
        return summary
    except (OSError, ValueError, KeyError):
        return None


@contextmanager
def record_step(state, stage):
    """Keep the observed stage spans out of the scheduling and handoff contracts."""
    meta = state.run_metadata
    queue = meta.get("specimen_pipeline") or {}
    if not queue or stage not in (Stage.MANIPULATION, Stage.EQUIPMENT, Stage.VISION, Stage.ANALYSIS,
                                   Stage.KNOWLEDGE, Stage.BO, Stage.GUARDIAN):
        yield
        return
    specimen = (state.current_experiment_spec or {}).get("specimen_id")
    if not specimen or not any(i.get("specimen_id") == specimen and i.get("status") == "testing"
                               for i in queue.get("items", ())):
        yield
        return
    if stage == Stage.MANIPULATION:
        from utils.utm_clear_cycle import current_clear
        name = "unload" if current_clear(state) else "load"
    elif stage == Stage.EQUIPMENT:
        name = "test"
    else:
        name = stage.value
    record = meta.get("workcell_stage_times")
    if not record or record.get("run_id") != state.run_id:
        record = meta["workcell_stage_times"] = dict(run_id=state.run_id, rows={})
    spans = record["rows"].setdefault(specimen, [])
    # Coalesce repeated polls within one stage. Limit retry history per specimen.
    if spans and spans[-1]["stage"] == name and spans[-1].get("end"):
        span = spans[-1]
        span.pop("end")
    else:
        span = {"stage": name, "start": datetime.now(timezone.utc).isoformat()}
        spans.append(span)
        del spans[:-32]
    try:
        yield
    finally:
        span["end"] = datetime.now(timezone.utc).isoformat()


def display_pipeline(state, pipeline):
    """Project measured queue timestamps only, even when a simulation is saved."""
    record = state.run_metadata.get("workcell_stage_times") or {}
    spans = record.get("rows", {}) if record.get("run_id") == state.run_id else {}
    items = []
    for row in pipeline.get("items", []):
        item = {k: v for k, v in row.items() if k != "catalog_observation"}
        if observed := spans.get(row.get("specimen_id")):
            item["stage_times"] = observed
        items.append(item)
    shown = {**pipeline, "items": items}
    schedule = state.run_metadata.get("workcell_schedule") or {}
    if pipeline.get("forecast_release") and schedule.get("run_id") == state.run_id:
        # The client needs counts and recent choices, not the optimizer training rows.
        public = {k: v for k, v in schedule.items() if k != "cost_samples"}
        if "cost_samples" in schedule:
            public["cost_sample_count"] = len(schedule["cost_samples"])
        shown["coordination"] = public
    return shown
