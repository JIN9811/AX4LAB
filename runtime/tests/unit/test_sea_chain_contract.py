"""Check SEA cost boundaries and explicit recovery of earlier receipt formats."""
import pytest

from learning.discrete_source_kg import choose
from workspaces.design.profiles import DesignError
from workspaces.design.service import DesignService
from workspaces.design.engine import request_sha256
from tests.unit.test_design_workspace_service import request


def test_decimal_utm_price_is_affordable_at_the_exact_budget():
    from tools.repository_layout.sandbox import require_boundary
    require_boundary()
    costs = {'fem': 10., 'utm': .1, 'fabrication': .2}
    trace = choose([1.,2.,3.], [(0,'fem',.1),(0,'utm',.12),(2,'fem',.2),(2,'utm',.22)],
                   costs, .3, noise_sd={'fem':.012,'utm':.005}, scale=.1, unit='j_per_g')
    assert trace['next'] and trace['next']['source'] == 'utm' and trace['next']['cost'] == .3


def test_existing_debit_can_recover_pins_only_on_an_exact_match(tmp_path):
    store = DesignService(tmp_path/'memory', tmp_path/'artifacts')
    try:
        payload = {'name':'Recover SEA receipt', 'request':request()}
        key = 'a'*64
        origin = {'proposal_sha256':key,'request_sha256':request_sha256(store.validate(request())['request'])}
        profile = store.create_profile(payload,sea_proposal=origin)
        store.update_profile(profile['id'],payload,1)
        old = {'route_digest':'d'*64,'charged_cost':1,'remaining_budget':2,'status':'proposal',
               'next':{'source':'fem','spoke_thickness_mm':3.,'request_sha256':'b'*64}}
        store.claim_sea_observation(profile['id'],2,key,old)
        bound = {**old,'observation_sha256':'e'*64,'next':{**old['next'],'proposal_sha256':'c'*64}}
        recover = lambda receipt: store.claim_sea_observation(profile['id'],2,key,receipt,recover=True)
        with pytest.raises(DesignError):
            recover({**bound,'remaining_budget':3})
        assert store.profile(profile['id'])['sea_observation'] == old
        recover(bound)
        recover(bound)
        assert store.profile(profile['id'])['sea_observation'] == bound
        with pytest.raises(DesignError):
            recover({**bound,'observation_sha256':'f'*64})
    finally:
        store.shutdown()


def test_only_unaffordable_pairs_remain_without_exhausting_the_balance():
    from tools.repository_layout.sandbox import require_boundary
    require_boundary()
    geometry = [1.,2.,3.]
    seen = [(0,'utm',.12),(0,'fem',.1),(2,'utm',.22),(2,'fem',.2),(1,'fem',.14)]
    trace = choose(geometry, seen, {'fem':1.,'utm':2.,'fabrication':3.}, 1.,
                   noise_sd={'fem':.012,'utm':.005}, scale=.1, unit='j_per_g')
    assert trace['next'] is None and trace['stop'] == 'no_eligible_action'


def test_older_workspace_instance_cannot_overwrite_a_committed_debit(tmp_path):
    args = (tmp_path/'memory', tmp_path/'artifacts')
    first = DesignService(*args)
    key = 'd'*64
    payload = {'name':'Pending observation', 'request':request()}
    origin = {'proposal_sha256':key,'request_sha256':request_sha256(first.validate(request())['request'])}
    profile = first.create_profile(payload,sea_proposal=origin)
    first.update_profile(profile['id'],payload,1)
    stale = DesignService(*args)
    try:
        receipt = {'remaining_budget':2,'charged_cost':1}
        first.claim_sea_observation(profile['id'],2,key,receipt)
        with pytest.raises(DesignError, match='changed|already'):
            stale.claim_sea_observation(profile['id'],2,key,{**receipt, 'remaining_budget':10})
        from workspaces.design.profiles import Store
        assert Store(first.store.path.parent).data['profiles'][profile['id']]['sea_observation'] == receipt
    finally:
        first.shutdown()
        stale.shutdown()
