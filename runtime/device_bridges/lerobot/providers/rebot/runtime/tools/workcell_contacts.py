"""Known contacts where world-mounted AX4LAB fixtures meet the fixed table."""
from copy import deepcopy

from moveit_msgs.msg import AllowedCollisionEntry


FIXTURE_SUPPORTS = (
    ('ax4lab_desk_fixed', 'table_top'),
    ('ax4lab_desk_fixed', 'table_underframe'),
    ('ax4lab_foamboard_fixed', 'table_top'),
)


def fixed_support_contacts(matrix, fixture_ids, robot):
    """Preserve the current ACM and add missing contacts for fixed supports only."""
    pairs = [(obj, support) for obj, support in FIXTURE_SUPPORTS if obj in fixture_ids]
    if not pairs:
        return matrix
    joints = {joint.find('child').get('link'):joint for joint in robot.findall('joint')}
    updated = matrix
    for fixture, support in pairs:
        link = support
        while link != 'world':
            joint = joints.get(link)
            if joint is None or joint.get('type') != 'fixed':
                break
            link = joint.find('parent').get('link')
        if link != 'world':
            continue
        if fixture in updated.entry_names and support in updated.entry_names:
            i,j = (updated.entry_names.index(name) for name in (fixture,support))
            if updated.entry_values[i].enabled[j] and updated.entry_values[j].enabled[i]:
                continue
        if updated is matrix:
            updated = deepcopy(matrix)
        for name in (fixture,support):
            if name not in updated.entry_names:
                updated.entry_names.append(name)
                for row in updated.entry_values:
                    row.enabled.append(False)
                updated.entry_values.append(AllowedCollisionEntry(enabled=[False]*len(updated.entry_names)))
        i,j = (updated.entry_names.index(name) for name in (fixture,support))
        updated.entry_values[i].enabled[j] = updated.entry_values[j].enabled[i] = True
    return updated
