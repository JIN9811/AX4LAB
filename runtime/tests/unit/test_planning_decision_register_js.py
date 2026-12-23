"""Executable regressions for Live GUI decision-register classification."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
PLANNING_JS = PROJECT_ROOT / "web" / "static" / "planning.js"


def _extract_function(source: str, name: str) -> str:
    marker = f"function {name}("
    start = source.find(marker)
    assert start >= 0, f"{name} helper is missing from planning.js"
    brace = source.find("{", start)
    assert brace >= 0
    depth = 0
    for index in range(brace, len(source)):
        if source[index] == "{":
            depth += 1
        elif source[index] == "}":
            depth -= 1
            if depth == 0:
                return source[start : index + 1]
    raise AssertionError(f"{name} helper body is incomplete")


def test_recovery_warning_is_not_counted_as_a_blocked_decision() -> None:
    source = PLANNING_JS.read_text(encoding="utf-8")
    helpers = "\n".join(
        _extract_function(source, name)
        for name in ("isBlockedDecisionEvent", "decisionRegisterCounts")
    )
    node = shutil.which("node")
    assert node, "node is required for planning.js decision-register tests"
    script = f"""
const liveApprovals = {{ pending: [], resolved: [], approvals: [] }};
{helpers}
const recovery = decisionRegisterCounts({{
  warnings: ["Emergency stop latch cleared"],
  decisionItems: [],
  state: {{ run_metadata: {{ orchestrator_decision_register: [] }} }},
  events: [
    {{
      event_type: "guardian_gate_decision",
      level: "WARNING",
      payload: {{ guardian_decision: {{ decision: "block" }} }},
    }},
    {{
      event_type: "run_emergency_resume",
      level: "WARNING",
      payload: {{ status: "resumed", control: "emergency_resume" }},
    }},
  ],
}});
const blocked = decisionRegisterCounts({{
  warnings: ["Guardian blocked unsafe action"],
  decisionItems: [],
  state: {{ run_metadata: {{ orchestrator_decision_register: [{{ decision: "block" }}] }} }},
  events: [{{
    event_type: "guardian_gate_decision",
    level: "WARNING",
    payload: {{ guardian_decision: {{ decision: "block" }} }},
  }}],
}});
console.log(JSON.stringify({{ recovery, blocked }}));
"""
    result = subprocess.run([node, "-e", script], check=True, capture_output=True, text=True)
    counts = json.loads(result.stdout)

    assert counts["recovery"]["blocked"] == 0
    assert counts["recovery"]["info"] == 2
    assert counts["blocked"]["blocked"] == 1
    assert counts["blocked"]["info"] == 0


def test_historical_guardian_event_does_not_restore_active_block_verdict() -> None:
    source = PLANNING_JS.read_text(encoding="utf-8")
    helpers = "\n".join(
        _extract_function(source, name)
        for name in ("orchestratorLatestObject", "orchestratorPrimaryDecision")
    )
    node = shutil.which("node")
    assert node, "node is required for planning.js decision-register tests"
    script = f"""
const latestReportPayload = () => ({{ decision: "block", reason_code: "OLD_EVENT" }});
{helpers}
const result = orchestratorPrimaryDecision({{
  metadata: {{}},
  controlPlane: {{}},
  decisions: [],
  handoffs: [{{ next_action: "block" }}],
}}, {{
  events: [{{ payload: {{ guardian_decision: {{ decision: "block" }} }} }}],
}});
console.log(JSON.stringify(result));
"""
    result = subprocess.run([node, "-e", script], check=True, capture_output=True, text=True)
    primary = json.loads(result.stdout)

    assert primary["decision"] == ""
    assert primary["latestDecision"] == {}


def test_chat_replies_cancelled_and_duplicate_resolutions_do_not_count_as_approval():
    source = PLANNING_JS.read_text(encoding="utf-8")
    helpers = "\n".join(_extract_function(source, name)
        for name in ("isBlockedDecisionEvent", "decisionRegisterCounts"))
    script = helpers + """
let liveApprovals = {pending: [], resolved: []};
const report = {state:{run_id:"run1",stage:"idle"},decisionItems:["Load setup","Loaded"],events:[]};
const afterLoad = decisionRegisterCounts(report);
const confirmed = {approval_id:"1",status:"resolved",decision:"approved",run_id:"run1"};
liveApprovals.resolved = [confirmed,confirmed,{...confirmed,approval_id:"2",decision:"cancelled"},
  {...confirmed,approval_id:"3",decision:"rejected"},{...confirmed,approval_id:"4",decision:""},
  {...confirmed,approval_id:"5",run_id:"other"}];
liveApprovals.pending = [{approval_id:"1"},{approval_id:"6"},{approval_id:"6"}];
report.state.run_metadata = {runtime_approvals:{
  same:{approval_id:"1",status:"approved"},pending:{approval_id:"6",status:"pending"},
  second:{approval_id:"7",status:"approved"}}};
const afterReview = decisionRegisterCounts(report);
console.log(JSON.stringify({afterLoad,afterReview}));
"""
    counts = json.loads(subprocess.check_output(["node", "-e", script], text=True))
    assert counts["afterLoad"] == {"approved": 0, "pending": 0, "blocked": 0, "info": 0}
    assert counts["afterReview"]["approved"] == 2
    assert counts["afterReview"]["blocked"] == 1
    assert counts["afterReview"]["pending"] == 1


def test_empty_decision_register_has_no_approval_or_warning_slices():
    source = PLANNING_JS.read_text(encoding="utf-8")
    functions = "\n".join(_extract_function(source, name) for name in
                          ("orcDecisionDonutOption", "renderOrcCanvasDecisionFallback"))
    script = functions + """
const dashboardFiniteNumber = Number, orcBaseChartTextStyle = () => ({}), colors = [];
const payload = {total:0, rows:["success","warning","danger","info"].map(color => ({color,value:0}))};
const ctx = new Proxy({fill(){colors.push(this.fillStyle)}}, {get:(obj,key)=>obj[key] || (()=>{})});
const orcCanvasFallbackSize = () => ({canvas:{},ctx,width:200,height:200});
const container = {classList:{add(){}},appendChild(){}};
renderOrcCanvasDecisionFallback(container,payload);
const empty = orcDecisionDonutOption(payload).series[0];
const one = orcDecisionDonutOption({total:1,rows:[{value:1,color:"green",label:"Approved"}]}).series[0];
console.log(JSON.stringify({empty,one,colors}));
"""
    data = json.loads(subprocess.check_output(["node", "-e", script], text=True))
    assert not data["empty"]["data"]
    assert data["empty"]["stillShowZeroSum"] is False
    assert data["empty"]["emptyCircleStyle"]["color"] in data["colors"]
    assert not set(data["colors"]) & {"success", "warning", "danger", "info"}
    assert data["one"]["data"][0]["value"] == 1
