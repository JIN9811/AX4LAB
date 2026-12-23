"""Search a reviewed Design family through the admitted controller and BO owner."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from agents.bo.agent import BOAgent
from orchestrator.approval_binding import fingerprint
from orchestrator.state import Mode
from tests.unit.test_catalog_series import configured
from tests.unit.test_design_agent_inputs import MODULE
from workspaces.design.catalog import DesignCatalog
from workspaces.design.engine import normalize_request, request_sha256
from workspaces.design.profiles import Store
from workspaces.design.setup_domain import SCHEMA, reviewed_domain, family_hash

REF = dict(design_profile_id="7" * 32, design_profile_revision=3)
PARAMETER = "strut_diameter_mm"


def profile(root, *, size=50.0, resolution=144, integer=False):
    saved = Store(root / "design_workspace")
    data = deepcopy(saved.data)
    request = normalize_request(
        dict(
            module_id=MODULE,
            geometry_id="voronoi" if integer else "simple_cubic",
            quality="final",
            resolution=resolution,
            provider_version="1.0.0",
            specimen_size_mm=[size] * 3,
            parameters=dict(site_count=16, strut_diameter_mm=2)
            if integer
            else dict(cell_size_mm=10.0, strut_diameter_mm=1.6),
        ),
        DesignCatalog(),
    )
    data["profiles"][REF["design_profile_id"]] = dict(
        id=REF["design_profile_id"],
        name="Simple Cubic",
        revision=REF["design_profile_revision"],
        request=request,
    )
    saved.save(data)
    domain = reviewed_domain(
        dict(
            schema=SCHEMA,
            **REF,
            parameter="site_count" if integer else PARAMETER,
            bounds=[8, 127] if integer else [1.6, 2.2],
        ),
        root,
    )
    return domain


def approved(c, *, limit=4, seed=0, warmup=2, integer=False):
    state = c._state
    domain = profile(c._paths.memory_root, integer=integer)
    settings = dict(parameter_space=domain, random_seed=seed, initial_design_size=warmup)
    state.run_metadata["bo_settings"] = deepcopy(settings)
    record = dict(
        status="applied",
        owner="bo_agent",
        request_id=f"space:bo_agent:{state.run_id}",
        run_id=state.run_id,
        expected=deepcopy(settings),
        readback=deepcopy(settings),
    )
    values = {"bo.parameter_space": domain}
    block = dict(
        block_id="bo",
        topic_key="bo.parameter_space",
        confirmed_proposal_id="space",
        agreement_status="confirmed",
        application_status="applied",
        confirmed_values=deepcopy(values),
        effective_values=deepcopy(settings),
        receipts=dict(bo_agent=deepcopy(record)),
    )
    proposal = dict(
        status="confirmed",
        proposal_id="space",
        target="next_run",
        values=deepcopy(values),
        block_id="bo",
        revision=17,
        validation=dict(status="valid", changes=dict(bo_agent=deepcopy(settings))),
        history=[dict(event="application_recorded", owner="bo_agent", receipt=deepcopy(record))],
    )
    store = SimpleNamespace(
        proposal=lambda key: deepcopy(proposal), snapshot=lambda: dict(blocks=[block])
    )
    c._setup_store = lambda: store
    bound = dict(
        run_id=state.run_id,
        session_id=c._planning_session_id,
        revisions=dict(space=17),
        space_sha256=fingerprint(domain),
    )
    state.run_metadata.update(
        experimental_setup_snapshot=dict(
            run_id=state.run_id,
            blocks=[block],
            admission=dict(proposal_ids=["space"], status="admitted", blockers=[]),
        ),
        experimental_setup_source=dict(session_id=c._planning_session_id, proposal_ids=["space"]),
        orchestrator_planning_boundary=dict(
            key=state.run_id + ":planning-design:test", bo_setup_binding=bound
        ),
    )
    c._record_cycle_budget(limit, mode=state.mode.value, source="fixture")
    return dict(**REF, material="PLA", specimen_size_mm=[50.0] * 3), domain, proposal


def publish(c, inputs, index, count=4):
    c._state.loop_count = index - 1
    result = c._publish_orchestrator_design_contract(
        deepcopy(inputs), cycle_index=index, total_cycles=count
    )
    return result, deepcopy(c._state.run_metadata["orchestrator_design_contract"])


def test_admitted_search_uses_lhs_on_the_registered_coordinate_only(tmp_path):
    c = configured(tmp_path)
    inputs, domain, _ = approved(c)
    original = deepcopy(inputs)
    seen = []
    for i in (1, 2):
        result, contract = publish(c, inputs, i)
        request = contract["geometry_request"]
        assert contract["phase"] == "catalog_request"
        assert contract["optimization"]["phase"] == "initial_design"
        assert contract["bo_setup_binding"]["space_sha256"] == fingerprint(domain)
        assert contract["optimization"]["seed"] == 0
        assert contract["optimization"]["initial_design_size"] == 2
        assert request["geometry_id"] == "simple_cubic"
        assert family_hash(request, PARAMETER) == domain["family_sha256"]
        assert result["geometry_request"] == request and "design_profile_id" not in result
        assert "design_profile_id" not in contract and "wall_thickness_mm" not in result
        seen.append(request["parameters"][PARAMETER])
    assert 1.6 <= min(seen) < 1.9 <= max(seen) <= 2.2
    assert inputs == original
    assert publish(c, inputs, 1)[0]["geometry_request"]["parameters"][PARAMETER] == seen[0]
    with pytest.raises(ValueError, match="accepted|acquisition"):
        publish(c, inputs, 3)


def search(tmp_path, **kwargs):
    c = configured(tmp_path)
    s = c._state
    s.run_id = "run"
    s.experiment_id = "exp"
    s.mode = Mode.LIVE
    a = approved(c, **kwargs)
    return c, *a


def analyze(s, contract, previous, score):
    from tests.unit.test_catalog_measurements import measured

    n = contract["cycle_index"]
    data = measured(n, limit=contract["total_cycles"], previous=previous, score=score)
    s.loop_count = data.loop_count
    spec = s.current_experiment_spec = data.current_experiment_spec
    s.latest_analysis = data.latest_analysis
    m = s.run_metadata
    for key in ("equipment_handoff", "specimen_pipeline"):
        m[key] = data.run_metadata[key]
    m["orchestrator_design_contract"] = deepcopy(contract)
    req = deepcopy(contract["geometry_request"])
    sha = request_sha256(req)
    src = contract["catalog_domain"]["provider_sha256"]
    spec.update(
        geometry_type=req["geometry_id"],
        geometry_request=req,
        source_fingerprint=src,
        candidate_fingerprint=sha,
    )
    spec["geometry_receipt"].update(
        request=deepcopy(req), request_sha256=sha, source_fingerprint=src
    )
    spec["geometry_receipt"]["artifacts"]["stl"]["sha256"] = sha
    s.latest_analysis["bo_handoff"]["parameters"]["geometry_request"] = deepcopy(req)


async def run_owner(s, tmp_path):
    from tests.unit.test_bo_agent import _CtxStub

    ctx = _CtxStub()
    ctx.artifact_run_root = tmp_path
    return await BOAgent()._run_task(s, ctx, settings=BOAgent._run_settings(s))


def accept(s, row):
    pipeline = s.run_metadata["specimen_pipeline"]
    (item,) = [r for r in pipeline["items"] if r["status"] == "testing"]
    pipeline["completed"] += 1
    item.update(
        status="accepted", accepted_order=pipeline["completed"], catalog_observation=deepcopy(row)
    )


async def test_reverse_completion_waits_then_optimizes_the_approved_axis(tmp_path):
    c, inputs, domain, _ = search(tmp_path)
    s = c._state
    m = s.run_metadata
    plans = {i: publish(c, inputs, i)[1] for i in (1, 2)}
    accepted = []
    values = []
    for n, score in [(2, 1.7), (1, 0.8), (3, 1.3), (4, 2.1)]:
        if n > 2:
            proposal = deepcopy(m["next_design_request"])
            assert proposal["index"] == n
            assert proposal["accepted"] == [r["digest"] for r in accepted]
            plans[n] = publish(c, inputs, n)[1]
            assert plans[n]["optimization"]["proposal"] == proposal["digest"]
            assert request_sha256(plans[n]["geometry_request"]) == proposal["request_sha256"]
        contract = plans[n]
        analyze(s, contract, accepted, score)
        if n == 2:
            m["specimen_pipeline"]["items"].append(
                dict(status="printing", ordinal=1, specimen_id="first")
            )
        result = await run_owner(s, tmp_path)
        assert result.success, result.summary
        data = result.data["bo_result"]
        from orchestrator.runtime_payload import compact_runtime_payload

        event = compact_runtime_payload({"bo_result": data})["bo_result"]
        view = c._planning_display_bo_result(
            compact_runtime_payload(c._planning_display_bo_result(event))
        )
        assert view["catalog_search"]["parameter"] == PARAMETER
        assert view["observations"][-1]["value"] == data["catalog_observation"]["value"]
        if data["optimization_phase"] == "propose_design":
            assert view["projection"]["x"] == data["projection"]["x"]
            assert len(view["projection"]["mean"]) == 96
            assert view["next_design_request"]["value"] == data["next_design_request"]["value"]
        row = data["catalog_observation"]
        value = contract["geometry_request"]["parameters"][PARAMETER]
        assert row["catalog_search_id"] == contract["optimization"]["search_id"]
        assert row["parameters"][PARAMETER] == value and value not in values
        values.append(value)
        assert row["ordinal"] == n and row["score"] == score
        assert data["parameter_space"] == domain
        assert data["observation_integrity"]["accepted_count"] == len(accepted) + 1
        if n == 2:
            assert data["optimization_phase"] == "awaiting_observations"
            assert not m.get("next_design_request") and not data["recommendation"]
        elif n == 4:
            assert data["optimization_phase"] == "final_report"
            assert not m.get("next_design_request") and not data["recommendation"]
            assert data["best_observation"] == row
        else:
            assert data["decision"]["decision"] == "propose_design"
            assert data["backend_active"] == "botorch" and data["model"]
            assert data["next_design_request"] == m["next_design_request"]
            point = m["next_design_request"]["value"]
            assert 1.6 <= point <= 2.2 and point not in values
            assert data["recommendation"]["parameters"] == {PARAMETER: point}
        accepted.append(row)
        accept(s, row)
    assert len(set(values)) == 4


async def first_pair(c, inputs, tmp_path):
    rows = []
    for n in (1, 2):
        contract = publish(c, inputs, n)[1]
        analyze(c._state, contract, rows, score=n / 10)
        result = await run_owner(c._state, tmp_path)
        assert result.success, result.summary
        row = result.data["bo_result"]["catalog_observation"]
        accept(c._state, row)
        rows.append(row)
    return rows


async def test_integer_lhs_then_exact_discrete_acquisition(tmp_path):
    c, inputs, domain, _ = search(tmp_path, integer=True)
    rows = await first_pair(c, inputs, tmp_path)
    x = sorted(r["value"] for r in rows)
    assert 8 <= x[0] < 68 <= x[1] <= 127
    for n in (3, 4):
        contract = publish(c, inputs, n)[1]
        req = contract["geometry_request"]
        value = req["parameters"]["site_count"]
        assert type(value) is int and 8 <= value <= 127 and value not in x
        x.append(value)
        assert family_hash(req, "site_count") == domain["family_sha256"]
        analyze(c._state, contract, rows, score=n / 10)
        result = await run_owner(c._state, tmp_path)
        assert result.success, result.summary
        row = result.data["bo_result"]["catalog_observation"]
        accept(c._state, row)
        rows.append(row)


async def test_stale_queue_duplicate_or_uncommitted_proposal_cannot_reach_design(tmp_path):
    c, inputs, domain, _ = search(tmp_path)
    rows = await first_pair(c, inputs, tmp_path)
    meta = c._state.run_metadata
    original = deepcopy(meta["next_design_request"])
    for bad in (
        dict(index=4),
        dict(accepted=[]),
        dict(search_id="other"),
        dict(value=1.2),
        dict(value=rows[0]["value"], request_sha256=rows[0]["request_sha256"]),
    ):
        corrupt = {**original, **bad}
        corrupt.pop("digest")
        meta["next_design_request"] = dict(corrupt, digest=fingerprint(corrupt))
        with pytest.raises(ValueError):
            publish(c, inputs, 3)
    meta["next_design_request"] = original
    item = meta["specimen_pipeline"]["items"][0]
    item["specimen_id"] = "changed"
    with pytest.raises(ValueError):
        publish(c, inputs, 3)
    item["specimen_id"] = item["catalog_observation"]["specimen_id"]
    item["catalog_observation"]["score"] = 0.0
    with pytest.raises(ValueError):
        publish(c, inputs, 3)


async def test_fail_before_fit_removes_old_recommendation(tmp_path):
    c, inputs, domain, _ = search(tmp_path)
    meta = c._state.run_metadata
    contract = publish(c, inputs, 1)[1]
    analyze(c._state, contract, [], 1.2)
    meta.update(next_design_request={"index": 5}, bo_agent={"ok": True})
    meta["orchestrator_design_contract"]["catalog_domain"]["provider_sha256"] = "unknown"
    with pytest.raises(ValueError):
        await run_owner(c._state, tmp_path)
    assert not meta.get("next_design_request") and not meta.get("bo_agent")


def test_integer_bo_supports_registered_ranges_larger_than_mixed_gp_enumeration():
    from agents.bo.catalog_search import _space
    from learning.botorch_backend import propose_next

    domain = dict(parameter="wave_count", bounds=[16, 512])
    result = propose_next(
        parameter_space=_space(domain, "integer"),
        observations=[
            dict(parameters={"wave_count": 33}, score=0.2),
            dict(parameters={"wave_count": 330}, score=0.4),
        ],
        pending=[dict(wave_count=512)],
        objective_direction="minimize",
    )
    point = result.candidate["wave_count"]
    assert type(point) is int and 16 <= point <= 512 and point not in (33, 330, 512)
    assert result.optimizer["function"] == "enumerate_discrete"
    assert result.model["pending_count"] == 1


async def test_accepted_design_82_survives_long_live_cards_and_uses_all_prior_measurements(
    tmp_path,
):
    c, inputs, _, _ = search(tmp_path, limit=82, warmup=81)
    s = c._state
    rows = []
    for n in range(1, 82):
        contract = publish(c, inputs, n, 82)[1]
        analyze(s, contract, rows, score=n / 100)
        result = await run_owner(s, tmp_path)
        assert result.success, result.summary
        row = result.data["bo_result"]["catalog_observation"]
        accept(s, row)
        rows.append(row)
    c._compact_planning_runtime_state()
    m = s.run_metadata
    assert [r["ordinal"] for r in m["bo_agent"]["observations"]] == list(range(1, 82))
    assert m["next_design_request"]["accepted"] == [r["digest"] for r in rows]
    proposed = publish(c, inputs, 82, 82)[1]
    assert (
        proposed["geometry_request"]["parameters"][PARAMETER] == m["next_design_request"]["value"]
    )


@pytest.mark.parametrize("change", ["backend", "score", "queue", "settings"])
async def test_during_optimization_failures_do_not_reuse_or_mislabel_a_proposal(
    tmp_path, monkeypatch, change
):
    from agents.bo import catalog_search
    from learning.botorch_backend import BoTorchBackendError

    c, inputs, _, _ = search(tmp_path)
    s = c._state
    m = s.run_metadata
    rows = []
    for n in (1, 2):
        contract = publish(c, inputs, n)[1]
        analyze(s, contract, rows, score=n / 100)
        if n == 1:
            result = await run_owner(s, tmp_path)
            assert result.success
            row = result.data["bo_result"]["catalog_observation"]
            accept(s, row)
            rows.append(row)

    async def race(contract, prior):
        if change == "backend":
            raise BoTorchBackendError("unavailable", failure_code="BOTORCH_DEPENDENCY_UNAVAILABLE")
        if change == "score":
            s.latest_analysis["objective_score"] = 2.3
        if change == "queue":
            m["specimen_pipeline"]["items"][0]["ordinal"] = 4
        if change == "settings":
            m["bo_settings"]["random_seed"] += 1
        return dict(next_design_request={"index": 3})

    monkeypatch.setattr(catalog_search, "acquire", race)
    response = await run_owner(s, tmp_path)
    assert not response.success
    assert not m.get("next_design_request") and not m.get("bo_agent")
    assert response.data["bo_result"]["failure_code"] == (
        "BOTORCH_DEPENDENCY_UNAVAILABLE" if change == "backend" else "BO_CATALOG_EVIDENCE_INVALID"
    )
