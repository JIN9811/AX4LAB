"""Bind semantic authoring operations to installed QM100T Skills, without ordering them."""
OPERATIONS = {
    'qm100t_prepare_specimen': ('configure_specimen', {}),
    'qm100t_select_return_3': ('select_return', {'preset': 3}),
    'qm100t_return_3': ('return', {'preset': 3}),
    'qm100t_observe_start_flash': ('verify_start', {}),
    'qm100t_set_speed_range': ('configure_speed_range', {}),
    'qm100t_zero_before_start': ('zero', {}),
    'qm100t_start': ('start', {}),
    'qm100t_monitor': ('monitor', {}),
    'qm100t_await_auto_return': ('await_auto_return', {}),
    'qm100t_select_return_2': ('select_return', {'preset': 2}),
    'qm100t_return_2': ('return', {'preset': 2}),
    'qm100t_collect_raw': ('collect_csv', {}),
    'qm100t_next_specimen': ('next_test', {}),
}


def authoring_contract():
    """Unordered primitive facts, independent of installed Flow order or versions.

    These describe the QM100T coaching case, not live device state. Callers may
    edit the scenario contract for a different specimen/task before authoring.
    """
    preset = {'$argument': 'preset'}
    contract = {
        'initial_state': {'specimen_configured': False, 'speed_configured': False,
            'zeroed': False, 'selected_preset': None, 'position_preset': None,
            'start_ready': False, 'test_started': False, 'test_terminated': False,
            'post_test_settled': False, 'results_collected': False, 'next_test_prepared': False},
        'operations': {
            'await_auto_return': {'requires': {'test_terminated': True},
                                 'effects': {'post_test_settled': True}},
            'collect_csv': {'requires': {'post_test_settled': True, 'no_contact': False},
                            'effects': {'results_collected': True}},
            'configure_specimen': {'effects': {'specimen_configured': True}},
            'configure_speed_range': {'effects': {'speed_configured': True, 'zeroed': False}},
            'monitor': {'requires': {'test_started': True}, 'effects': {'test_terminated': True}},
            'next_test': {'requires': {'results_collected': True, 'position_preset': 2},
                          'effects': {'next_test_prepared': True}},
            'return': {'requires': {'selected_preset': preset},
                       'effects': {'position_preset': preset, 'start_ready': False, 'zeroed': False}},
            'select_return': {'effects': {'selected_preset': preset}},
            'start': {'requires': {'specimen_configured': True, 'speed_configured': True,
                                   'start_ready': True, 'zeroed': True, 'position_preset': 3},
                      'effects': {'test_started': True}},
            'verify_start': {'requires': {'position_preset': 3}, 'effects': {'start_ready': True}},
            'zero': {'requires': {'position_preset': 3}, 'effects': {'zeroed': True}},
        },
        'outcomes': [
            {'condition': 'normal', 'terminal': '__complete__',
             'requires': {'position_preset': 2, 'results_collected': True, 'next_test_prepared': True}},
            {'condition': 'no_contact', 'terminal': '__stopped__',
             'requires': {'position_preset': 2, 'results_collected': False}},
        ],
        'condition_requirements': {'no_contact': {'test_terminated': True}},
    }
    # A single-cycle proposal ends when next-trial preparation has handed off.
    # All listed steps run on the normal path, including any appended tail.
    for operation in contract['operations'].values():
        operation.setdefault('requires', {})['next_test_prepared'] = False
    return contract


def installed_bindings(flow):
    bindings = []
    for block in flow['blocks']:
        skill = block.get('skill', {})
        key = skill.get('skill_id')
        if key in OPERATIONS:
            op, args = OPERATIONS[key]
            bindings.append({'operation': op, 'arguments': dict(args), 'block_id': block['id'],
                'skill_id': key, 'version': skill['skill_version']})
    return bindings
