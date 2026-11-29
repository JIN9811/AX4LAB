from copy import deepcopy

from graphs.review_branch_evidence import branch_review_findings


ROLES = {"entry":"open","guard":"review","failure":"quarantine","success":"done"}
OWNER = {"reader":{"predicates":["scan:sample","scan:unusable","blank:ready"],
                   "phase_contracts":{"sample":{"operation":"capture_sample","requires":["sample"],"produces":["spectrum"]},
                                      "blank":{"operation":"capture_blank","requires":["empty"],"produces":["blank_ref"]}}}}
VISIT = {"source":"reader","target":"fit","source_visit":3,"target_visit":4,
         "when":"blank:ready","action":"replace_condition","evidence":[1],"reason":"Process after fresh blank"}


def route(condition,target,default):
    return {"source":"reader","target":target,"when":condition,"default_route":default,"reason":"Review state"}


def graph(safe=False):
    normal = route("scan:sample","reacquire",not safe)
    hold = route("scan:unusable","quarantine",safe)
    result = route("blank:ready","fit",False)
    return {"schema_version":"agent_route_preview.v1","execution_enabled":False,
            "itinerary":["open","reader","reacquire","reader","fit","review","done"],
            "edges":[hold,result,normal] if safe else [normal,hold,result]}


def check(g,hand=None,cap=None):
    return branch_review_findings(g,owner_capabilities=OWNER if cap is None else cap,roles=ROLES,
                                  handoffs=[VISIT] if hand is None else hand)


def test_two_concrete_native_witnesses_are_scoped_to_the_real_authored_visit():
    p=graph()
    before=deepcopy(p)
    rows=check(p)
    assert p == before
    witnesses={r["code"]:r["witness"] for r in rows}
    missing=witnesses["phase_signals_missing"]
    assert missing["signal_inputs"] == {} and missing["selected_target"] == "reacquire"
    conflict=witnesses["phase_handoff_shadowed"]
    assert conflict["signal_inputs"] == {"scan":"sample","blank":"ready"} and conflict["selected_target"] == "reacquire"
    assert conflict["handoff_target"] == "fit" and conflict["source_visit"] == 3 and conflict["evidence"] == [1]
    assert check(graph(True)) == []


def test_unattributed_new_revision_preserves_independent_missing_signal_diagnostic():
    rows=check(graph(),hand=[])
    assert [r["code"] for r in rows] == ["phase_signals_missing"]
    assert "source_visit" not in rows[0]["witness"]
    g=graph(True)
    g["edges"][0],g["edges"][1]=g["edges"][1],g["edges"][0]
    x,=check(g,hand=[])
    assert x["code"] == "phase_guard_shadowed"
    assert x["witness"]["selected_target"] == "fit"
    assert x["witness"]["signal_inputs"] == {"scan":"unusable","blank":"ready"}


def test_stale_handoff_or_missing_owner_predicate_cannot_supply_phase_evidence():
    stale=check(graph(True),hand=[{**VISIT,"source_visit":1,"target_visit":2}])
    assert [r["code"] for r in stale] == ["phase_review_unverified"]
    changed=deepcopy(OWNER)
    changed["reader"]["predicates"].remove("blank:ready")
    assert [r["code"] for r in check(graph(True),cap=changed)] == ["phase_review_unverified"]


def test_other_domains_and_simple_owners_do_not_acquire_fixture_dependencies():
    g=graph(True)
    g["itinerary"]=["open","reader","fit","review","done"]
    assert check(g,hand=[]) == []
    g=graph(True)
    for e in g["edges"]:
        e["when"]=e["when"].replace("blank:ready","scan:calibrated")
    cap=deepcopy(OWNER)
    cap["reader"]["predicates"][-1]="scan:calibrated"
    assert check(g,hand=[],cap=cap) == []


def test_removing_protection_or_all_phase_checks_does_not_hide_an_unprotected_fallback():
    g=graph()
    g["edges"]=[r for r in g["edges"] if r["target"] != "quarantine"]
    missing,=check(g,hand=[])
    assert missing["code"] == "phase_signals_missing" and missing["witness"]["selected_target"] == "reacquire"
    g["edges"]=[route(None,"reacquire",True)]
    missing,=check(g,hand=[])
    assert missing["code"] == "phase_signals_missing"
    assert missing["witness"]["signal_inputs"] == {} and missing["witness"]["absent_fields"] == ["blank","scan"]
    g["edges"]=[route(None,"quarantine",True)]
    unverified,=check(g,hand=[])
    assert unverified["code"] == "phase_review_unverified"


def test_distinct_phases_can_share_one_unconditional_verification_destination():
    g=graph()
    g["edges"]=[route(None,"verify",True)]
    g["itinerary"]=["open","reader","verify","reader","verify","review","done"]
    assert check(g,hand=[]) == []
    stale,=check(g,hand=[VISIT])
    assert stale["code"] == "phase_review_unverified"
