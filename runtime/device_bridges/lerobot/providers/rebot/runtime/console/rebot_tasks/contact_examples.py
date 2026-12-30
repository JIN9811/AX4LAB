"""Author normal saved tasks, sharing one editable contact program per side."""
from copy import deepcopy

from .contact import DEFAULTS, RATE_KEYS, STROKE


def bed_clear(side):
    # Apply the opening only to the sweep, independently of grasp calibration.
    width_mm = 30.
    # Start 5 mm left of the taught X in each printer's front-left bed frame.
    # Keep the approach 4.1 mm above the uncorrected bed. Only the force
    # controller probes the last 2 mm. Reserve the rest of the 20 mm command
    # for measured fingertip lag, without shifting the hover or bed plane.
    base = {k:v for k,v in DEFAULTS[STROKE].items() if k not in RATE_KEYS}
    params = dict(base, operation='run', arm=side, frame='printer_'+side,
                  x_mm=117.63, y_mm=26.91, pitch_deg=45.7, width_mm=width_mm,
                  bed_correction_mm=-6.9, z_offset_mm=-2., travel_mm=13.,
                  velocity=.7, contact_n=2., target_n=2., touchdown_mm_s=2., tracking_mm=7., stroke_mm=50., direction_deg=-90.,
                  level_sweep=True, finish_sweep=True, direct_retreat=True)
    return dict(schema_version=1,id='bed-clear-'+side,name='Bed Clear · '+side.title(),
                description='X2D front purge line. Seek with the two fingertips, sweep toward the door, lift and return. Force values are joint-torque estimates.',
                root=dict(id='sweep',type=STROKE,label='Fingertip sweep',params=params,children=[]),
                layout={'sweep':{'x':0,'y':0}})


def unit_cell_clear(side, bed_correction_mm):
    """X2D unit cell. Use the fixed lower edge independently of finger opening."""
    task = bed_clear(side)
    task.update(id='unit-cell-clear-'+side, name='Unit Cell · Bed Clear · '+side.title(),
                description='Pull the purge line using the lower edge of the gripper body. No pickup.')
    task['root']['label'] = 'Gripper body sweep'
    task['root']['params'].update(contact_surface='body_edge', x_mm=122., y_mm=12.,
                                  width_mm=100., pitch_deg=16.2,
                                  bed_correction_mm=bed_correction_mm)
    return task


def parallel_pick(source,side,*,contact=None):
    copy = deepcopy(source)
    [pick] = [child for child in copy['root']['children'] if child['type']=='MtcTransfer'
              and child['params']['source']=='printer_'+side and child['params']['destination']=='held_home']
    pick['params']['mtc']['during_grasp'] = contact['id'] if contact else 'bed-clear-'+side
    pick['label'] = 'GraspNet + Bed Clear'
    title = 'Printer + Bed Clear → Scale → UTM · '+side.title()
    copy.update(id='printer-clear-scale-utm-'+side,name=title,
                description='Capture once. Sweep during GraspNet inference and return to the captured pose before picking.')
    copy['root']['label'] = title
    if contact:
        copy['id'] = 'unit-cell-printer-clear-scale-utm-'+side
        copy['name'] = copy['root']['label'] = 'Unit Cell · '+title
    return copy
