import pytest

from graphs.review_branch_evidence import branch_review_findings


def guard_case(default, *, name="inspection", decision_field="decision"):
    roles = {"entry":"open", "guard":name, "success":"finish", "failure":"hold"}
    choices = [("continue","next_sample"),("finish","finish"),("hold","hold")]
    owners = {name:{"predicates":[f"{decision_field}:{decision}" for decision,_ in choices]},"next_sample":{}}
    g = {"schema_version":"agent_route_preview.v1","execution_enabled":False,
         "nodes":[{"id":"next_sample","role":"capability"}],
         "itinerary":["open","next_sample",name,"finish"],
         "edges":[{"source":name,"target":dst,"when":f"{decision_field}:{val}","default_route":dst==default}
                  for val,dst in choices]}
    return branch_review_findings(g,owner_capabilities=owners,roles=roles,handoffs=[])


@pytest.mark.parametrize("name,field",[("inspection","review.conclusion"),("guardian","guardian_decision")])
def test_absent_decision_must_not_silently_resume_scientific_work(name, field):
    finding, = guard_case("next_sample",name=name,decision_field=field)
    assert finding["code"] == "guard_decision_missing" and finding["source"] == name
    assert finding["witness"] == {"signal_inputs":{}, "absent_fields":[field], "selected_target":"next_sample"}


@pytest.mark.parametrize("dest",["finish","hold"])
def test_empty_decision_resolving_to_terminal_does_not_raise_operational_progress_finding(dest):
    assert guard_case(dest) == []
