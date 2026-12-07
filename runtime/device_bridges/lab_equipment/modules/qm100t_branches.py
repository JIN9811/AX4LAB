"""Declarative QM branch modules; the Cycle supplies verified condition facts."""
BRANCH_TARGETS = {
    'qm100t_monitor': ('qm100t_select_return_2', '__stopped__', '__blocked__'),
    'qm100t_return_2': ('__stopped__', '__blocked__'),
}

MODULES = ({
    'module_id': 'qm_no_contact', 'version': '1.0.0', 'condition': 'qm_no_contact',
    'label': 'No specimen contact',
    'description': 'No contact within the travel limit; stopped and unloaded state verified.',
    'profile_ids': ['utm_6db4e847e56c439a'], 'targets': BRANCH_TARGETS,
    'default_route': 'Continue normal flow', 'fact_owner': 'qm100t_cycle',
},)
