from types import SimpleNamespace as NS
import pytest
from experiments.device_selection import RS
from experiments.workcell import Workcell, Busy
from orchestrator.state import Mode, OrchestratorState


def beds():
    return dict(policy="auto", selected="a", allowed=["a","b"], options=[
        dict(profile_id=k, enabled=True, verified=True, read_only=False, station="printer_"+side,
             camera_key="cam_"+side, protocol="bambu_lan_v1")
        for k,side in zip("ab",["left","right"])])


def test_auto_routes_match_two_different_stations_and_task_revisions():
    from app.device_capabilities import reviewed_routes
    p = beds()
    jobs = [dict(id="printer-scale-utm-left",revision=11),dict(id="printer-scale-utm-right",revision=12)]
    options = reviewed_routes(p, jobs)
    assert [(r["printer"],r["station"],r["camera"],r["task"]["revision"]) for r in options] == [
        ("a","printer_left","cam_left",11),("b","printer_right","cam_right",12)]
    p["options"][0]["read_only"] = True
    assert [r["printer"] for r in reviewed_routes(p, jobs)] == ["b"]
    p["policy"] = "fixed"
    assert not reviewed_routes(p, jobs)


def test_print_resolver_can_use_other_reviewed_station(monkeypatch):
    from device_bridges.printer_fleet import dispatch
    from app.device_capabilities import reviewed_routes
    policy = dict(policy="auto", active_profile_id="a", allowed_profile_ids=["a","b"],
                  revisions={"a":"1","b":"2"}, station="printer_left")
    p = beds()
    rows = {r["profile_id"]:NS(**r) for r in p["options"]}
    manager = NS(config=NS(profile=rows.__getitem__))
    monkeypatch.setattr(dispatch,"snapshot",lambda _:policy)
    monkeypatch.setattr(dispatch,"revision",lambda m,p:policy["revisions"][p.profile_id])
    monkeypatch.setattr(dispatch,"candidate",lambda m,p,c:dict(vars(p),resource="printer:"+p.profile_id,
                        revision=policy["revisions"][p.profile_id],age_sec=1,ready=True,claimed=p.profile_id=="a"))
    routes = reviewed_routes(p,[dict(id="printer-scale-utm-right", revision=12)])
    spec = dict(printer_selection=policy, printer_profile_id="b",active_cam_camera_key="cam_right",
                mtc_task=routes[0]["task"],fabrication_route=routes[0])
    result,needs = dispatch.choose(manager,dict(experiment_spec=spec),None)
    assert result["printer_profile_id"]=="b" and needs["station"]=="printer_right"
    rows["b"].station="printer_left"
    with pytest.raises(ValueError):
        dispatch.choose(manager,dict(experiment_spec=spec),None)


def test_scale_is_a_shared_resource_not_an_independent_slot(tmp_path):
    state=OrchestratorState(mode=Mode.LIVE,run_id="run",experiment_id="exp")
    state.current_experiment_spec=dict(specimen_id="s",experiment_devices=dict(robot=RS,utm="press"),
                                        cas_scale=dict(profile_id="cas"))
    cell=Workcell(tmp_path)
    ticket=cell.begin(state,"manipulation")
    assert "scale:cas" in ticket["resources"]
    state.current_experiment_spec["specimen_id"]="b"
    with pytest.raises(Busy):
        cell.begin(state,"manipulation")


def test_no_unattended_route_without_disposal_or_cas():
    from app.workcell_review import schedule
    view = dict(routes=beds()["options"],cas_scale={"profile_id":"p"})
    with pytest.raises(ValueError, match="removal"):
        schedule(view,3,2,True)
    view["removal"] = {"task_id":"clear_utm_to_disposal","revision":3}
    assert schedule(view,3,2,True)["limit"] == 3
    with pytest.raises(ValueError, match="stages"):
        schedule(dict(view,stages=["design","specimen","equipment"]),3,2,True)
    with pytest.raises(ValueError):
        schedule(view,3,3,True)
    del view["cas_scale"]
    with pytest.raises(ValueError):
        schedule(view,3,2,True)


def test_rs_removal_requires_separate_bound_authorization():
    from experiments.removal import issue, authorized
    state=OrchestratorState(mode=Mode.LIVE,run_id="r",experiment_id="e")
    state.current_experiment_spec=dict(specimen_id="one", specimen_size_mm=[50]*3,
                                       experiment_devices=dict(robot=RS))
    task=dict(task_id="clear_utm_to_disposal", revision=7, target="physical", mode="planning")
    state.current_experiment_spec["removal"]=task
    assert not authorized(state)
    issue(state, task)
    assert authorized(state)
    state.loop_count += 1
    assert not authorized(state)


def test_wrong_destination_is_not_clearance_evidence():
    from device_bridges.lerobot.saved_runs import receipt
    params=dict(operation="run", source="utm_platen", destination="table",
                mtc=dict(branches=[dict(stages=[dict(target=s) for s in
                       ("place","open","detach","retreat","home")])]))
    run=dict(status="SUCCEEDED", plan_only=False, finished_at="now", id="test",task_id="clear_utm_to_disposal",
             snapshot=dict(id="clear_utm_to_disposal", root=dict(id="x",type="MtcTransfer",params=params)),
             node_states=dict(x="SUCCESS"))
    assert receipt(run)["utm_removal"]["robot_run_id"]=="test"
    params["destination"] = "disposal"
    assert not receipt(run).get("utm_removal")
    params["destination"]="utm_platen"
    assert not receipt(run).get("utm_removal")
