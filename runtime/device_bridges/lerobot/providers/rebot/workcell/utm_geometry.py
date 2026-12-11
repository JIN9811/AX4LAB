"""Place UTM assets whose vertices were baked at the reference gap."""


def group_z_transform(kinematics, gap_mm, group):
    """Return the local Z translation in metres and Z scale for a mesh group."""
    reference = kinematics['reference_gap_mm'] / 1000
    delta = gap_mm / 1000 - reference
    if group == 'Crosshead':
        return delta, 1.0

    old_bottom = kinematics['lower_surface_z'] + reference + kinematics['upper_stack']
    if group.startswith('BellowsLower'):
        deck = kinematics['deck_height']
        scale = (old_bottom + delta - deck) / (old_bottom - deck)
        return deck * (1 - scale), scale
    if group.startswith('BellowsUpper'):
        old_top = old_bottom + kinematics['crosshead_thickness']
        top_under = kinematics['top_under']
        scale = (top_under - old_top - delta) / (top_under - old_top)
        return old_top + delta - scale * old_top, scale
    return 0.0, 1.0
