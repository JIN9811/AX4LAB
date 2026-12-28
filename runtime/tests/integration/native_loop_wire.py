"""A closed, deterministic responder at the final vLLM HTTP send (no egress)."""
from collections import Counter
import csv
import hashlib
import json
import re
from pathlib import Path
from time import monotonic

import httpx

BASE = "https://native-loop.invalid/v1"
MODEL = "fixture-native-model"
OWNERS = {"orchestrator", "design", "specimen", "vision", "manipulation", "equipment",
          "analysis", "knowledge", "bo", "guardian"}
EXPECTED_CALLBACKS = {"vision.utm_runtime.start": 2, "lerobot.active_robot_cam.capture": 1,
    "lerobot.rollout.start": 1, "lerobot.rollout.status": 1, "vision.utm_specimen_presence.capture": 1,
    "equipment.pyautogui.run": 8, "vision.equipment_cross_check": 2,
    "equipment.pyautogui.screenshot": 1, "device.health": 1}


def configure(configs, *, base_url=BASE, model=MODEL):
    """Bind the test controller to one endpoint without enabling model management."""
    system = configs["system"]
    system["system"].pop("run_root", None)
    system["vllm"]["nemoclaw_k8s"]["enabled"] = False
    system["llm_connections"]["endpoints"] = {
        ident: dict(id=ident, provider=provider, base_url=url, model=model,
                    capabilities={"text": True, "vision": True})
        for ident, provider, url in (("local-main", "vllm", base_url), ("api-main", "openai", "https://unused.invalid/v1"))
    }
    configs["models"]["backend"]["fallback"] = "vllm"


def attach(controller, guard, monkeypatch, paths):
    ctx = controller._deps.agent_context
    assert ctx.active_backend == "vllm" and ctx.force_real_llm_in_test and not ctx.allow_mock_fallback
    assert Path(ctx.artifact_run_root) == controller._deps.run_root == paths.run_root
    assert ctx.paths == paths
    ctx.backend_fallbacks["vllm"] = "vllm"
    ctx.fallback_backend = ctx.fallback_backends["vllm"] = ctx.primary_backends["vllm"]
    wire = guard.native_wire = Wire()

    async def post(client, url, **kwargs):
        return wire.reply(url, kwargs["json"])

    monkeypatch.setattr(httpx.AsyncClient, "post", post)


def _packet(content, marker):
    return json.JSONDecoder().raw_decode(content[content.index(marker) + (0 if marker.startswith("{") else len(marker)):].lstrip())[0]


def _equipment_packet(prompt):
    """Read this stateless request alone, using exactly the legends the model sees."""
    header, body = prompt.split("\nCONTEXT:\n", 1)
    if "Object keys may be unquoted identifiers." in header:
        # Match complete JSON strings first; identifier keys outside them are
        # the sole extension. Never evaluate provider text as code.
        body = re.sub(r'"(?:[^"\\]|\\.)*"|([A-Za-z_$][A-Za-z0-9_$]*):',
            lambda m: json.dumps(m[1]) + ":" if m[1] else m[0], body)
    packet = json.JSONDecoder().raw_decode(body.lstrip())[0]
    legend = _packet(prompt, "\nWIRE MAP:\n") if "\nWIRE MAP:\n" in prompt.split("\nCONTEXT:\n", 1)[0] else {}
    def names(v):
        if legend and isinstance(v, str) and v.startswith("@"):
            i, slash, suffix = v[1:].partition("/")
            return legend["dirs"][int(i)] + suffix if slash else legend["names"][int(i)]
        if isinstance(v, dict):
            return {names(k): names(x) for k, x in v.items()}
        if isinstance(v, list):
            return [names(x) for x in v]
        return v
    packet = names(packet)
    shared = packet.get("shared_values", [])
    single = packet.get("shared_value_encoding", "").startswith("[n]")
    def refs(v):
        if shared and single and isinstance(v, list) and len(v) == 1 and type(v[0]) is int:
            return refs(shared[v[0]])
        if shared and not single and isinstance(v, dict) and set(v) == {"$"}:
            return refs(shared[v["$"]])
        if isinstance(v, list):
            return [refs(x) for x in v]
        if isinstance(v, dict):
            return {k: refs(x) for k, x in v.items()}
        return v
    def rows(v):
        if isinstance(v, list):
            return [rows(x) for x in v]
        if not isinstance(v, dict):
            return v
        if set(v) == {"literal_object"}:
            return {k: rows(x) for k,x in v["literal_object"].items()}
        if set(v) == {"encoding", "shared", "columns", "rows", "missing_fields"}:
            # Only complete encoded rows can be classified as tables, escapes or ordinary records.
            return [rows({**v["shared"], **{k: x for k,x in zip(v["columns"], row)
                    if k not in v["missing_fields"].get(str(i), [])}}) for i,row in enumerate(v["rows"])]
        return {k: rows(x) for k,x in v.items()}
    return {k: rows(refs(v)) for k,v in packet.items() if k not in {"shared_value_encoding", "shared_values"}}


class Wire:
    def __init__(self):
        self.rows = []
        self.errors = []
        self.equipment_budgets = {}
        self.started = monotonic()

    def reply(self, url, payload):
        owner = payload.get("metadata", {}).get("module_id")
        task = payload.get("metadata", {}).get("requested_task_type")
        try:
            assert str(url) == BASE + "/chat/completions" and payload["model"] == MODEL
            assert owner in OWNERS
            offered = {t["function"]["name"]: t["function"]["parameters"] for t in payload.get("tools", ())}
            if not offered:
                assert (owner, task) == ("guardian", "guardian_reasoning")
                name = "advisory"
                message = {"role": "assistant", "content": "Synthetic advisory only; retain deterministic gates."}
                finish = "stop"
            else:
                assert payload["tool_choice"] == "auto"
                assert owner == "design" or payload["parallel_tool_calls"] is False
                content = next(m["content"] for m in payload["messages"] if m["role"] == "user")
                images = [p for p in content if p["type"] == "image_url"] if isinstance(content, list) else []
                prompt = content[0]["text"] if isinstance(content, list) else content
                name, args = self.choose(owner, offered, prompt, images)
                if owner == "equipment":
                    b = payload["metadata"]["harness_budget"]
                    reserve = b.get("reserved_image_tokens", 0)
                    capacity = b["context_window_tokens"] - b["overhead_tokens"] - b["reserved_output_tokens"]
                    assert b["prompt_utf8_bytes"] + reserve <= capacity == 29696
                    self.equipment_budgets[name] = (b["prompt_utf8_bytes"], reserve)
                assert set(offered[name]["required"]) <= set(args) <= set(offered[name]["properties"])
                message = {"role": "assistant", "content": None, "tool_calls": [
                    {"id": f"wire-{len(self.rows) + 1}", "type": "function",
                     "function": {"name": name, "arguments": json.dumps(args)}}]}
                finish = "tool_calls"
        except Exception as exc:
            self.errors.append((owner, task, type(exc).__name__, sorted(offered) if 'offered' in locals() else []))
            raise
        self.rows.append((owner, name))
        return httpx.Response(200, request=httpx.Request("POST", url), json={"model": MODEL,
            "choices": [{"finish_reason": finish, "message": message}]})

    def choose(self, owner, offered, prompt, images):
        args = {"reason": "Checked the synthetic request and the offered contract."}
        if owner == "orchestrator":
            name = "prepare_handoff"
            packet = _packet(prompt, '{"operation"')
            assert packet["operation"] == "decide_orchestration"
            args.update(candidate=packet["context"]["handoff_candidates"][0], evidence_refs=["boundary:result"])
        elif owner == "design":
            name = "accept_candidate"
            rows = _packet(prompt, '{"context"')["context"]["candidates"]
            cid = next(r["candidate_id"] for r in rows if r["evaluation"]["validity"]["status"] == "pass"
                       or (r["evaluation"]["validity"]["status"] == "pending"
                           and r["evaluation"].get("request_preflight", {}).get("status") == "pass"))
            args.update(candidate_id=cid, evidence_refs=["candidate:" + cid])
        elif owner == "specimen":
            name = "execute_fabrication"
            args.update(specimen_id=_packet(prompt, '{"context"')["context"]["specimen_id"], evidence_refs=["context:request"])
        elif owner in {"vision", "manipulation", "equipment"}:
            choices = {"vision": ["execute_verification", "accept_visual_evidence"],
                       "equipment": ["execute_stacked_workflow", "accept_workflow_result"],
                       "manipulation": ["propose_configured_rollout", "propose_configured_replay", "accept_task_result"]}
            name, = (n for n in choices[owner] if n in offered)
            props = offered[name]["properties"]
            for key in set(offered[name]["required"]) - {"reason", "evidence_refs"}:
                assert key in {"contract_id", "proposal_id", "revision"}
                args[key], = props[key]["enum"]
            if owner == "vision":
                review = name == "accept_visual_evidence"
                assert len(images) == (2 if review else 0)
                args["evidence_refs"] = ["frame:current" if review else "context:task"]
            else:
                if owner == "equipment":
                    packet = _equipment_packet(prompt)
                    blocks = {b["id"]: b for b in packet["flow"]["blocks"]}
                    contracts = [(b["id"], b["skill"], b["vision"]) for b in blocks.values()]
                    for s in packet["skills"]:
                        assert s["binding_ref"] == "flow.blocks[id=block_id].skill"
                        assert blocks[s["block_id"]]["skill"]["skill_id"]
                    assert {i for i, _, v in contracts if v["enabled"] and v["task_id"]} == {
                        "prepare_next_specimen", "restore_robot_clearance"}
                    assert all(v["blocking"] is False for _, _, v in contracts)
                    specimen = packet["incoming_handoff"]["records"]["specimen_result"]["evidence"]
                    checks = specimen["design_workspace_receipt"]["checks"]
                    assert checks["bounds_mm"] and checks["wall_thickness"] == checks["physical_printability"] == "unchecked"
                    signal = specimen["vision_verification"]["vision_signal"]["signals"]
                    if isinstance(signal, dict):
                        signal = [{"signal": s, **signal["facts"][i]} for s,i in signal["observations"]]
                    values = [{k: row[k] for k in ("signal", "experiment_id", "confidence", "stable_for_ms") if k in row}
                              for row in signal]
                    assert any("stable_for_ms" in row and "confidence" in row and "experiment_id" in row for row in values)
                    if name == "execute_stacked_workflow":
                        self.selection_contract = contracts, checks, values
                    else:
                        assert packet["success"] is True and (contracts, checks, values) == self.selection_contract
                args["evidence_refs"] = props["evidence_refs"]["items"]["enum"]
        elif owner == "analysis":
            name, = (n for n in ("analyze", "accept") if n in offered)
        elif owner == "knowledge":
            if set(offered) == {"inspect_evidence"}:
                return "inspect_evidence", {}
            return "publish_context", {"summary": "No reusable synthetic claim.", "source_ids": [],
                                       "no_knowledge_reason": "Synthetic fixture only."}
        elif owner == "bo":
            if "accept_recommendation" in offered:
                name = "accept_recommendation"
                ref, = (r for r in offered[name]["properties"]["evidence_refs"]["items"]["enum"] if r.startswith("candidate:"))
                args.update(candidate_id=ref.removeprefix("candidate:"), evidence_refs=[ref])
            elif "run_optimizer" in offered:
                name = "run_optimizer"
                args["evidence_refs"] = ["context:request", "diagnostics:current"]
            else:
                name = "inspect_diagnostics"
                args["evidence_refs"] = ["context:observations"]
        else:
            raise AssertionError("unexpected owner or protocol")
        return name, args


async def verify_cycle(controller, guard, printer, equipment, monkeypatch):
    from agents.harness.journal import load_task_snapshots
    import app.bootstrap as bootstrap
    ctx = controller._deps.agent_context
    run = controller._state.run_id
    run_dir = controller._deps.run_root / run
    wire = guard.native_wire
    counts = Counter(c["tool"] for c in guard.simulated_boundary_requests)
    assert counts == EXPECTED_CALLBACKS
    assert not guard.denied and not wire.errors
    assert {owner for owner, _ in wire.rows} == OWNERS
    assert wire.rows.count(("bo", "run_optimizer")) == wire.rows.count(("bo", "accept_recommendation")) == 1
    assert wire.rows.count(("design", "accept_candidate")) == 2
    assert wire.rows.count(("vision", "accept_visual_evidence")) == 2
    assert not any(call["tool"] == "printer.publish_project_file" for call in printer["calls"])
    saved = equipment["saved"]
    assert saved["sha"] == hashlib.sha256(Path(saved["path"]).read_bytes()).hexdigest()
    assert all(c["run_id"] == run for c in equipment["calls"])
    assert Counter(c["program_id"] for c in equipment["calls"]) == Counter(equipment["programs"].keys())
    analysis = controller._state.latest_analysis
    # The virtual instrument generates a geometry-specific curve. Compare
    # with its original export, independent of the analysis and plot code.
    with Path(saved["path"]).open(newline="", encoding="utf-8-sig") as stream:
        samples = list(csv.DictReader(stream))
    assert len(samples) == saved["row_count"] > 1
    peak = max(samples, key=lambda row: float(row["force_N"]))
    assert analysis["ok"]
    assert analysis["utm_metrics"]["full_curve_peak_force_N"] == float(peak["force_N"]) > 0
    assert analysis["utm_metrics"]["full_curve_displacement_at_peak_mm"] == float(peak["displacement_mm"])
    journal = load_task_snapshots(run_dir / "harness", run_id=run)
    monkeypatch.setattr(bootstrap, "load_runtime", lambda: controller)
    from app import main
    monkeypatch.setattr(main, "controller", controller)
    assert ctx.active_backend == "vllm" and ctx.primary_backend._endpoint_routes["local-main"]["base_url"] == BASE
    async with httpx.ASGITransport(app=main.app) as transport:
        response = await transport.handle_async_request(httpx.Request("GET", f"http://fixture/api/runs/{run}"))
        await response.aread()
        assert response.status_code == 200
        detail = response.json()
    rows = detail["task_snapshots"]
    assert {r["task_id"] for r in rows} == {r["task_id"] for r in journal}
    assert all(r["status"] == "completed" and r["run_id"] == run for r in rows)
    assert ctx.harness_coordinator.status() == {"active_count": 0, "queued_count": 0, "max_tasks": 2}
    assert ctx.llm_lease.status()["active_count"] == 0
    owners = {r["task_id"]: r["module_id"] for r in rows if r["name"] == "module.invocation"}
    assert set(owners.values()) == OWNERS
    children = [r for r in rows if r["name"] == "module.decision"]
    assert len(children) == 2 and all(owners[c["parent_task_id"]] == "design" for c in children)
    sessions = Counter()
    for row in rows:
        if row.get("native_sessions"):
            assert sum(row["native_owners"].values()) == row["native_sessions"]
            sessions.update(row["native_owners"])
            assert row["native_ms"] > 0 and not row["native_errors"]
    if guard.engine:
        from agents.harness.native_engine import shutdown
        await shutdown()
        assert guard.native_starts == 1
        assert sum(sessions.values()) == len(wire.rows)
        assert sessions == Counter(owner for owner, _ in wire.rows)
        assert sum(row.get("native_proposals", 0) for row in rows) == sum(
            tool != "advisory" for _, tool in wire.rows)
    print("NATIVE_CYCLE", json.dumps({"native": sessions, "processes": guard.native_starts, "wire": len(wire.rows), "tasks": len(rows), "io": counts,
          "equipment_text_image_units": wire.equipment_budgets,
          "journal_bytes": sum(p.stat().st_size for p in (run_dir / "harness").glob("*.jsonl")),
          "elapsed_s": round(monotonic() - wire.started, 2)}))
