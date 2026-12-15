import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
from pydantic import ValidationError

from tests.unit.test_experimental_planning import VALIDATE, planning_clients, session, submit_review


@pytest.fixture
def recipes():
    from app import experiment_recipes
    return experiment_recipes


def test_transfer_rehearsal_binds_two_vision_operations_and_never_authorizes(recipes):
    local = recipes.installation()
    example = recipes.example("transfer")
    result = recipes.rehearse(example, local)
    assert result["status"] == "rehearsed" and result["execution_enabled"] is False
    assert [step["operation"] for step in result["trace"]] == [
        "lab_perception", "specimen_transfer", "placement_verification",
        "utm_compression_cycle", "utm_measurement_analysis", "guardian_decision"]
    assert result["measurement"] == {"value": 200.0, "unit": "N", "metric": "peak_force_n"}
    assert result["source"] == "synthetic"
    assert result["physical_checks"][0]["status"] == "unknown"
    assert result["physical_checks"] and not result["physical_ready"]
    restored = recipes.unpack(json.loads(json.dumps(result["export"])))
    again = recipes.rehearse(restored, recipes.installation())
    assert again["result_digest"] == result["result_digest"]
    assert not any(x in json.dumps(result["export"]) for x in ["run_id", "profile_id", "approval", "http:", "trace"])


@pytest.mark.parametrize("metric,unit,expected", [
    ("energy_absorption_50pct_mj", "mJ", 1000), ("specific_energy_absorption_j_per_g", "J/g", .1),
    ("displacement_at_peak_mm", "mm", 10), ("strain_at_peak", "1", .5)])
def test_protocol_calculates_interpolated_half_gauge_without_later_peak(recipes, metric, unit, expected):
    local = recipes.installation()
    recipe = recipes.example("analysis", metric)
    points = [{"displacement_mm": x, "force_N": f} for x, f in [(0,0), (5,100), (15,300)]]
    result = recipes.rehearse(recipe, local, points=points)
    assert result["measurement"] == {"metric": metric, "unit": unit, "value": pytest.approx(expected)}
    assert result["source"] == "unverified_input" and result["execution_enabled"] is False
    for invalid in (points[:2], points[::-1], [points[0], points[1], points[1], points[2]]):
        with pytest.raises(ValueError):
            recipes.rehearse(recipe, local, points=invalid)


def test_inputs_cannot_confer_authority_change_units_or_skip_transfer_verification(recipes):
    doc = recipes.pack(recipes.example("transfer"))
    doc["recipe"]["height_mm"] = 30
    with pytest.raises(ValueError):
        recipes.unpack(doc)
    for patch in ({"approval_id": "old"}, {"height_mm": True}, {"height_mm": float("inf")},
                  {"unit": "kg"}, {"method": "shell"}, {"source": "physical"}, {"operations": []}):
        with pytest.raises(ValueError):
            recipes.Recipe.model_validate({**doc["recipe"], **patch})
    omitted = doc["recipe"].copy()
    omitted["operations"] = [op for op in omitted["operations"] if op != "placement_verification"]
    with pytest.raises(ValueError):
        recipes.Recipe.model_validate(omitted)
    local = recipes.installation()
    del local["bindings"]["utm_compression_cycle"]
    result = recipes.rehearse(recipes.example(), local)
    assert result["status"] == "blocked" and not result["trace"] and "measurement" not in result
    assert result["issues"][0]["operation"] == "utm_compression_cycle"
    no_mass = recipes.example("compression", "specific_energy_absorption_j_per_g").model_dump()
    no_mass["mass_g"] = None
    assert recipes.rehearse(recipes.Recipe.model_validate(no_mass), recipes.installation())["status"] == "blocked"


def test_no_model_or_server_required_after_install(tmp_path, recipes):
    args = [sys.executable, "-m", "app.experiment_recipes"]
    first = json.loads(subprocess.check_output(args, text=True))
    path = tmp_path / "recipe.json"
    path.write_text(json.dumps(first["export"]))
    second = json.loads(subprocess.check_output(args + ["--recipe", str(path)], text=True))
    assert first["measurement"]["value"] == 200 and first["result_digest"] == second["result_digest"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("handoff_no_external")
async def test_orc_to_recipe_is_read_only_and_revalidates_locally(monkeypatch, tmp_path, planning_clients):
    async with session(monkeypatch, tmp_path, planning_clients, explicit=True) as (live, body, client):
        ref = await submit_review(client, body)
        before = live.controller._planning_intake_scope()
        report = (await client.post(VALIDATE, json=ref)).json()
        assert "operation_unbound" in report["holds"]
        suggestion = report["rehearsal"]
        assert suggestion["route"] == "compression" and suggestion["metric"] == "peak_force_n"
        api = "/api/planning/recipes"
        catalog = (await client.get(api)).json()
        assert catalog["equipment"]["adapter"] == "utm"
        assert catalog["equipment"]["deployed_skills"] == 0
        assert "profile_id" not in json.dumps(catalog)
        assert "utm_measurement_analysis" in catalog["bindings"]
        template = catalog["examples"]["compression"]
        reply = await client.post(api + "/rehearse", json={"recipe": template})
        assert reply.status_code == 200, reply.text
        assert reply.json()["status"] == "rehearsed" and not reply.json()["execution_enabled"]
        document = reply.json()["export"]
        assert (await client.post(api + "/import", json=document)).json()["recipe"] == template
        document["recipe"]["unit"] = "kN"
        assert (await client.post(api + "/import", json=document)).status_code in (409, 422)
        assert live.controller._planning_intake_scope() == before


def test_owner_constraints_for_a_rehearsal_are_ordered(recipes):
    names = recipes.operations("transfer")
    report = dict(graph_compiled=True, holds=["operation_unbound"],
                  metrics=[{"metric":"peak_force_n", "unit":"N"}],
                  stage_path=["idle", *(recipes.OPERATIONS[n].stage for n in names), "complete"])
    steps = [{"stage":recipes.OPERATIONS[n].stage, "operation":n} for n in names]
    assert recipes.suggest(report, steps)["route"] == "transfer"
    steps[0], steps[2] = steps[2], steps[0]
    assert recipes.suggest(report, steps) is None


def test_optional_campaign_component_is_not_implied_by_kit(monkeypatch):
    import experiments.disconnected_lab as kit
    monkeypatch.setattr(kit, "verification_kit_enabled", lambda: True)
    monkeypatch.setattr(kit, "find_spec", lambda name: None if name == "app.campaign_chat" else object())
    assert not kit.campaign_chat_enabled()


def test_rehearsal_only_metrics_do_not_expand_approved_execution():
    from agents.analysis.research_protocols import PROTOCOLS
    assert "strain_at_peak" not in PROTOCOLS
    assert "energy_absorption_50pct_mj" not in PROTOCOLS


@pytest.mark.parametrize("key,wrong", [
    ("id: vision", "id: replacement"),
    ("handler: agent.vision_agent", ""),
    ("verify_placement:", "unused_phase:"),
    ("produces: [vision_manipulation_completion]", "produces: [other_result]"),
])
def test_altered_local_module_cannot_bind_transfer(tmp_path, monkeypatch, recipes, key, wrong):
    from graphs import recipe_bindings
    source = Path(recipe_bindings.__file__).parent
    root = tmp_path / "graphs"
    for part in ("modules", "configs"):
        shutil.copytree(source / part, root / part)
    monkeypatch.setattr(recipe_bindings, "__file__", str(root / "recipe_bindings.py"))
    recipe = recipes.example("transfer")
    assert recipes.rehearse(recipe, recipes.installation())["status"] == "rehearsed"
    path = root / "modules/vision/module.yaml"
    original = path.read_text()
    assert key in original
    path.write_text(original.replace(key, wrong))
    assert recipes.rehearse(recipe, recipes.installation())["status"] == "blocked"
