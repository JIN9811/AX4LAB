"""Code-installed branch catalog, shared by the API, editor and graph projection."""
from copy import deepcopy
from .modules.qm100t_branches import MODULES as QM_MODULES

BRANCH_MODULES = QM_MODULES
BRANCH_CONDITIONS = {m['condition']: {'label': m['label'], 'description': m['description']}
                     for m in BRANCH_MODULES}


def branch_catalog(profile_id, *, equipment_module=None):
    from utils.equipment_profiles import is_qm_profile
    qm = is_qm_profile(profile_id) if equipment_module is None else equipment_module == 'qm100t'
    return [dict(deepcopy(m), profile_ids=[profile_id]) for m in BRANCH_MODULES
            if profile_id in m['profile_ids'] or (qm and m['fact_owner'] == 'qm100t_cycle')]


def branch_targets(profile_id, blocks, *, equipment_module=None):
    labels = {b['id']: b.get('label') or b['id'] for b in blocks}
    labels.update({'__stopped__': 'Stop without result', '__blocked__': 'Keep stopped'})
    modules = branch_catalog(profile_id, equipment_module=equipment_module)
    result = {}
    for block in blocks:
        targets = dict.fromkeys(t for m in modules for t in m['targets'].get(block['id'], ()))
        result[block['id']] = [{'target': t, 'label': labels[t]} for t in targets if t in labels]
    return result
