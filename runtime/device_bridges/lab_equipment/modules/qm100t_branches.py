"""Declarative QM branch modules; the Cycle supplies verified condition facts."""
from utils.equipment_profiles import LEGACY_QM_PROFILE_ID

BRANCH_TARGETS = {
    'qm100t_monitor': ('qm100t_select_return_2', '__stopped__', '__blocked__'),
    'qm100t_return_2': ('__stopped__', '__blocked__'),
}

MODULES = ({
    'module_id': 'qm_no_contact', 'version': '1.0.0', 'condition': 'qm_no_contact',
    'label': 'No specimen contact',
    'description': 'No contact within the travel limit; stopped and unloaded state verified.',
    'profile_ids': [LEGACY_QM_PROFILE_ID], 'targets': BRANCH_TARGETS,
    'default_route': 'Continue normal flow', 'fact_owner': 'qm100t_cycle',
},)
