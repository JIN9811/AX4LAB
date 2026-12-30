"""Contact calibration of the printer desk in this workcell, in millimetres."""
import numpy as np

# The left fingertip met the white top at world Z 207.65 mm. The optical
# support plane was 196.23 mm. Keep the base, feet and the wood bench fixed.
NOMINAL_TOP_MM = 748.0
LEG_EXTENSION_MM = 11.4
TOP_MM = NOMINAL_TOP_MM + LEG_EXTENSION_MM
# Only the desk was touched. Retain independently registered device datums
# instead of adding the desk contact correction to each pick/place operation.
EQUIPMENT_OFFSET_MM = -LEG_EXTENSION_MM
EQUIPMENT_MOUNT_MM = TOP_MM + EQUIPMENT_OFFSET_MM
FLOOR_MM = -551.7688617938609
TOP_THICKNESS_MM = 18.0
APRON_BOTTOM_MM = 552.0
APRON_HEIGHT_MM = TOP_MM - TOP_THICKNESS_MM - APRON_BOTTOM_MM
APRON_CENTER_MM = APRON_BOTTOM_MM + APRON_HEIGHT_MM / 2


def desk_vertices(name, vertices, source_top_m):
    """Fit either the product mesh or an existing workcell mesh to the same height."""
    out = np.array(vertices, dtype=float, copy=True)
    dz = TOP_MM / 1000 - source_top_m
    if name.startswith('foot_') or abs(dz) < 1e-7:
        return out
    z = out[:, 2]
    if name.startswith('leg_'):
        z += dz * (z - z.min()) / np.ptp(z)
    else:
        z += dz
    return out


def calibrate_layout(layout, top_mm=TOP_MM, equipment_offset_mm=EQUIPMENT_OFFSET_MM):
    """Move only between mounting datums. Preserve individual device trims."""
    desk = next(e for e in layout['entities'] if e['id'] == 'desk')
    previous = desk.get('top_mm', NOMINAL_TOP_MM)
    delta = top_mm - previous
    mount_delta = (top_mm + equipment_offset_mm) - (previous + desk.get('equipment_offset_mm', 0.))
    for e in layout['entities']:
        if e.get('parent') != 'desk':
            continue
        if e['asset'] in ('scale', 'printer'):
            e['xyz_mm'][2] += mount_delta
        elif e['asset'] == 'foamboard':
            e['xyz_mm'][2] += delta / 2
    desk.pop('d555_z_correction_mm', None)
    desk.update(top_mm=top_mm, equipment_offset_mm=equipment_offset_mm)
    return layout
