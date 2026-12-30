"""Bed-local targets. Read the next position during planning, advance on release."""
import json
import math
from pathlib import Path

# One independent, repeatable scramble per bed. Do not use the run UUID as a
# seed: that restarts the sequence on every grasp candidate and every episode.
SEEDS = {'printer_left': 8319, 'printer_right': 2954}


def disk_offset(surface, index, radius_mm):
    from scipy.stats import qmc
    engine = qmc.Sobol(d=2, scramble=True, seed=SEEDS[surface])
    if index:
        engine.fast_forward(index)
    angle, area = engine.random(1)[0]
    r = radius_mm * math.sqrt(area)
    return r * math.cos(math.tau * angle), r * math.sin(math.tau * angle)


def _path(root, surface):
    if surface not in SEEDS:
        raise ValueError('Select the left or right printer bed.')
    return Path(root) / (surface + '-sampling.json')


def next_index(root, surface):
    try:
        return int(json.loads(_path(root,surface).read_text())['next_index'])
    except FileNotFoundError:
        return 0


def confirm_placement(root, surface, sample):
    """A repeated detach notification must never count twice."""
    path = _path(root, surface)
    if next_index(root, surface) > sample['index']:
        return
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(dict(next_index=sample['index']+1, last=sample), allow_nan=False))
    temporary.replace(path)


def pack_bed(count, width_mm, depth_mm, *, tool_width_mm, approach_mm,
             margin_mm=5., bed_mm=(256.,256.)):
    """Non-overlapping parallel approach lanes, entry at local negative Y.

    A complete lane reserves the gripper width, not just the part width.
    An occupied row further back must clear the leading end of the fingers.
    This specifies targets and their order. MTC still solves the actual arm.
    """
    if type(count) is not int or count < 1:
        raise ValueError('Choose a positive integer specimen count.')
    if (not all(type(v) in (int,float) and math.isfinite(v) and v > 0
                for v in (width_mm,depth_mm,tool_width_mm,*bed_mm))
            or not all(type(v) in (int,float) and math.isfinite(v) and v >= 0
                       for v in (approach_mm,margin_mm))):
        raise ValueError('Invalid bed or gripper dimensions.')
    sx = max(tool_width_mm,width_mm)
    sy = depth_mm + approach_mm
    pitch_x, pitch_y = sx + margin_mm, sy + margin_mm
    cols = max(0, math.floor((bed_mm[0]-margin_mm)/pitch_x))
    rows = max(0, math.floor((bed_mm[1]-margin_mm)/pitch_y))
    if count > cols*rows:
        raise ValueError(f'Only {cols*rows} positions fit with the selected gripper clearance.')
    lanes = min(cols,count)
    used = math.ceil(count / lanes)
    slots = []
    for row in range(used):
        for col in range(min(lanes, count-len(slots))):
            x = (col-(lanes-1)/2)*pitch_x
            y = ((used-1)/2-row)*pitch_y-approach_mm/2
            slots.append(dict(place=len(slots)+1, pick=count-len(slots),
                              xy_mm=[x,y], bed_xy_mm=[x+bed_mm[0]/2,y+bed_mm[1]/2]))
    return dict(capacity=cols*rows, bed_mm=list(bed_mm), pitch_mm=[pitch_x,pitch_y],
                footprint_mm=[width_mm,depth_mm], lane_width_mm=sx, approach_mm=approach_mm,
                entry='negative_y', slots=slots)


def main(argv=None):
    """Return a millimetre layout for review. This never advances a bed cursor."""
    import argparse
    parser = argparse.ArgumentParser(description='Preview printer bed loading and pickup order in local millimetres.')
    parser.add_argument('--count', type=int, required=True)
    parser.add_argument('--width-mm', type=float, required=True)
    parser.add_argument('--depth-mm', type=float, required=True)
    parser.add_argument('--tool-width-mm', type=float, required=True)
    parser.add_argument('--approach-mm', type=float, required=True)
    parser.add_argument('--margin-mm', type=float, default=5.)
    args = parser.parse_args(argv)
    try:
        layout = pack_bed(**vars(args))
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(layout, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
