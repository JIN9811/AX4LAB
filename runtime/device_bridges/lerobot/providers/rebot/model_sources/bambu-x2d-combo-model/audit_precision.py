#!/usr/bin/env python3
"""Report metrology gaps instead of treating simulator compatibility as accuracy."""
import json
import numpy as np
from model import ROOT,load_model,pose_transforms


def main():
    params,links,parts=load_model()
    profile=json.loads((ROOT/'sources/bambustudio/Bambu Lab X2D 0.4 nozzle.json').read_text())
    by_name={p['name']:p for p in parts}
    pose=params['default_pose']
    _,tf=pose_transforms(links,pose)
    nozzle=tf['toolhead_x'][2,3]*1000
    cover_bottom=by_name['g00_b012']['vertices'][:,2].min()*1000
    rod=by_name['g05_b000']
    rod_bottom=(rod['vertices'][:,2].min()+tf[rod['link']][2,3])*1000
    discrepancies=[]
    for key,measured in [('extruder_clearance_height_to_lid',cover_bottom-nozzle),
                         ('extruder_clearance_height_to_rod',rod_bottom-nozzle)]:
        reference=float(profile[key])
        discrepancies.append(dict(parameter=key,source_model_mm=round(float(measured),4),
                                  official_slicer_mm=reference,difference_mm=round(float(measured-reference),4),
                                  resolution='Confirm physical datums before changing geometry.'))
    _,end=pose_transforms(links,pose|{'bed_down_mm':260})
    floor=by_name['g00_b002']['vertices'];floor_top=float(floor[:,2].max())
    brackets=[p for p in parts if p['label'].startswith('Bed support bracket')]
    overlaps=[]
    for p in brackets:
        v=p['vertices']+end[p['link']][:3,3]
        overlap=np.minimum(v.max(0),floor.max(0))-np.maximum(v.min(0),floor.min(0))
        if np.all(overlap>0):
            overlaps.append(dict(part=p['name'],overlap_aabb_mm=(overlap*1000).tolist(),
                                 note='AABB overlap identifies a physical dimension inconsistency; not an exact penetration-depth calculation.'))
    report=dict(ready_for_sim_to_real=False,source_geometry='photo-based geometry with evidence-derived dimension corrections',
        raw_source_discrepancies_mm={'nozzle_to_lid':28.0,'nozzle_to_lower_rod':11.8},
        current_nozzle_height_mm=float(nozzle),
        current_datum_method=params['dimensions']['main_nozzle_height_mm'],
        official_profile_discrepancies=discrepancies,full_stroke_floor_overlap_candidates=overlaps,
        physical_measurements_required=[
            'Printer support plane to main nozzle tip (mm), with nozzle identity and switching state.',
            'Main printable square center X/Y and plate surface Z at a recorded machine Z.',
            'Clear door opening, hinge line and open-door angle/clearance.',
            'Head/fan/nozzle envelopes and rod location relative to the main nozzle.',
            'Printer-base transform in the robot/table frame, checked at independent points.',
            'Contact friction/compliance only if the task simulates sliding, adhesion or plate flex.'
        ],
        unavailable_from_saved_d555='New handheld interior RGB-D is retained in sources/d555-scan-reference. It supplies metric visible surfaces, but missing/specular surfaces and incomplete global registration prevent certified nozzle/bed/chassis datum calibration.',
        geometry_policy='Do not cure interference by arbitrary shifts or disable collisions. Measurements must resolve these candidates.')
    (ROOT/'exports/precision_audit.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
