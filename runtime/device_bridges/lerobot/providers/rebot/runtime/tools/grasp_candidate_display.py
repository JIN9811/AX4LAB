"""One RViz grasp overlay, separate from the full planning candidate pool."""
import numpy as np


def select_planned_grasp(node, index, target, *, width=None):
    """Retain the solved TCP, including face centering and jaw reversal."""
    source = node.candidates
    row = source[index][0] if 0 <= index < len(source) else None
    node.display_candidate = index
    node.planned_grasp_visual = dict(
        source=source, index=index, target=np.asarray(target).copy(),
        width=float(width if width is not None else row[1]),
        depth=float(row[3]) if row is not None else .04)
    # Raw pregrasp menu actions no longer describe this adjusted full-route solve.
    server = getattr(node, 'server', None)
    if server is not None:
        for i in range(len(source)):
            server.erase(f'grasp_{i}')
        server.applyChanges()
        node.candidate_menus = []


def displayed_grasp(node):
    if node.phase in ('INFER', 'PLANNING'):
        return None
    index = getattr(node, 'display_candidate', 0)
    selected = getattr(node, 'planned_grasp_visual', None)
    if selected and selected['source'] is node.candidates and selected['index'] == index:
        return (index, selected['target'], selected['width'], selected['depth'], True)
    if 0 <= index < len(node.candidates):
        row, target, _, _ = node.candidates[index]
        return index, target, float(row[1]), float(row[3]), False
    return None


def grasp_lines(target, width, depth):
    # grasp_targets() has already moved the origin to the fingertip plane.
    # Applying +depth here a second time draws the jaws beyond their real tips.
    rear = -.04 - depth
    local = np.array([[0., width/2, 0.], [rear, width/2, 0.],
                      [0., -width/2, 0.], [rear, -width/2, 0.],
                      [rear, width/2, 0.], [rear, -width/2, 0.]])
    return local @ target[:3, :3].T + target[:3, 3]
