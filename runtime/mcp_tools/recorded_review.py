"""A single archive snapshot, projected through read-only owner tools."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from utils.run_outcomes import cycle_outcome


@dataclass(frozen=True)
class ReviewTool:
    owner: str
    name: str
    card: str
    description: str


TOOLS = (
    ReviewTool(
        "design",
        "read_design",
        "specimens",
        "Read specimen geometry, dimensions and design parameters.",
    ),
    ReviewTool(
        "specimen",
        "read_fabrication",
        "progress",
        "Read printer assignment, job, action and fabrication status.",
    ),
    ReviewTool(
        "vision",
        "read_inspection",
        "verification",
        "Read camera inspection attempts and fixture release observation.",
    ),
    ReviewTool(
        "equipment",
        "read_test",
        "raw",
        "Read UTM test number, acquisition mode and curve provenance.",
    ),
    ReviewTool(
        "guardian", "read_decision", "decision", "Read recorded Guardian decision and review count."
    ),
    ReviewTool(
        "knowledge",
        "read_knowledge",
        "outcomes",
        "Read the run's recorded knowledge stage status and attempt count.",
    ),
    ReviewTool(
        "bo",
        "read_optimization",
        "optimization",
        "Read optimization phase and whether there is a proposal.",
    ),
    ReviewTool(
        "manipulation",
        "read_transfer",
        "execution",
        "Read recorded manipulation status, attempt count and UTM clearance.",
    ),
    ReviewTool(
        "analysis",
        "read_measurement",
        "measured_response",
        "Read recorded mass and peak load values in N and displacement in mm. "
        "Distinguish the evaluation-window peak from the full curve peak.",
    ),
)


def snapshot(root: Path, run_id: str, cycle: int) -> dict:
    """Resolve once so delegated reads cannot drift into another cycle."""
    if type(cycle) is not int or cycle < 1:
        raise ValueError("Select a recorded cycle.")
    record = cycle_outcome(root, run_id, cycle)
    if cycle not in record["cycles"]:
        raise ValueError("Cycle not recorded.")
    return record


def read_record(record: dict, tool: ReviewTool) -> dict:
    stage = record["stages"].get(tool.owner, {})
    result = {
        "cycle": record["cycle"],
        "specimen_id": record.get("specimen_id"),
        "stage_status": stage.get("status", "missing"),
    }
    cell = record.get("cell", {})
    measurement = record.get("measurement") or {}
    result["attempts"] = stage.get("attempts")
    if tool.owner == "design":
        result.update(record.get("design") or {})
        if not result.get("geometry") and cell.get("geometry"):
            result["geometry"] = cell["geometry"]
        result["dimensions_mm"] = cell.get("dimensions_mm")
    elif tool.owner == "specimen":
        result.update(cell.get("printer") or {})
        result["existing_specimen"] = (record.get("design") or {}).get("existing_specimen")
    elif tool.owner == "vision":
        result["frame_at"] = (record.get("clear_frame") or {}).get("captured_at")
        result["released"] = cell.get("released")
    elif tool.owner == "equipment":
        result.update(
            test_no=measurement.get("test_no"),
            mode=measurement.get("mode"),
            points=cell.get("point_count"),
            curve_source=cell.get("curve_source"),
        )
    elif tool.owner == "guardian":
        result["decision"] = record.get("guardian")
    elif tool.owner == "bo":
        result.update(record.get("bo") or {})
    elif tool.owner == "manipulation":
        result.update(side=cell.get("side"), clearance=record.get("clearance"))
    elif tool.owner == "analysis":
        # Transfer records can contain the verified balance reading before analysis.
        if measurement.get("mass_g") is None and cell.get("mass_g") is not None:
            measurement = {**measurement, "mass_g": cell["mass_g"]}
        result.update(
            {
                key: measurement.get(key)
                for key in (
                    "mass_g",
                    "peak_force_N",
                    "displacement_at_peak_mm",
                    "peak_force_limit_mm",
                    "full_curve_peak_force_N",
                    "full_curve_displacement_at_peak_mm",
                )
            }
        )
    return result


def evidence(record: dict, tool: ReviewTool) -> dict:
    url = "/api/review/{}/outcomes?".format(record["run_id"]) + urlencode(
        {"cycle": record["cycle"]}
    )
    if tool.owner in ("specimen", "equipment", "manipulation", "design"):
        url = "/api/virtual-lab/hud?" + urlencode(
            {"run_id": record["run_id"], "cycle": record["cycle"]}
        )
    measurement = record.get("measurement") or {}
    return {
        "owner": tool.owner,
        "card": f"{tool.owner}.{tool.card}",
        "tool": tool.name,
        "url": url,
        "data": read_record(record, tool),
        "artifact": (record.get("clear_frame") or {}).get("url")
        if tool.owner == "vision"
        else measurement.get("csv_url")
        if tool.owner in ("analysis", "equipment")
        else None,
    }


def create_server(record: dict, tools: tuple[ReviewTool, ...], receipts: dict):
    from mcp.server.fastmcp import FastMCP

    server = FastMCP("archive", host="127.0.0.1", stateless_http=True, json_response=True)

    def bind(tool):
        # The card and read tool share this immutable archive snapshot only.
        # Accessing a resource alone never counts as a completed delegated tool.
        @cache
        def projected():
            return evidence(record, tool)

        # No run IDs, commands, routes or path parameters are accepted from the model.
        async def read() -> dict[str, Any]:
            item = projected()
            receipts[tool.name] = item
            return item["data"]

        server.add_tool(read, name=tool.name, description=tool.description)

        @server.resource(
            "ax4lab://recorded/" + tool.owner + "/" + tool.card,
            name=tool.owner + "." + tool.card,
            mime_type="application/json",
        )
        def card() -> dict:
            return projected()

    for tool in tools:
        bind(tool)
    return server
