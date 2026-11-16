"""Bounded six-family verification; only generation and optional local CLI slicing.

Run with isolated output and memory roots. No printer transport is constructed.
"""
import argparse
import json
from pathlib import Path
from workspaces.design.catalog import DesignCatalog
from workspaces.design.engine import generate_geometry
from utils.printing_requirements import initial_requirements

FAMILIES = ('straight', 'curved', 'sinusoidal', 'honeycomb', 'twisted', 'crossed')


def verify(output, *, bambu=False, families=FAMILIES):
    output = Path(output).absolute()
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    for family in families:
        row = {'family':family, 'hardware_actions':False}
        try:
            root = output/family
            receipt = generate_geometry({'module_id':'airless_tire_designer',
                'geometry_id':'airless_'+family,'provider_version':'1.0.0'}, root/'geometry',
                identity={}, catalog=DesignCatalog())
            row.update(geometry_valid=receipt['final_geometry_valid'], artifacts=receipt['artifacts'],
                       request=receipt['request'])
            if bambu:
                from device_bridges.printer_fleet.bridge import BambuSlicerConfig, BambuStudioSlicerRunner
                runtime = Path(__file__).resolve().parents[1]
                runner = BambuStudioSlicerRunner(BambuSlicerConfig(enabled=True,
                    executable_path=str(runtime/'install/bambustudio/bambu-studio-wrapper'),
                    output_dir=str(root/'slice'), timeout_sec=120), repo_root=output)
                stl = root/'geometry/geometry.stl'
                row['slice'] = runner.slice(stl, specimen_id=family, auto_orient=False,
                    experiment_spec={'printing_requirements':initial_requirements(stl)})
        except Exception as exc:
            row.update(error=str(exc), error_type=type(exc).__name__)
        rows.append(row)
        print(f"{family}: geometry={row.get('geometry_valid')} slice={row.get('slice',{}).get('failure_code', row.get('slice',{}).get('ok'))}", flush=True)
    report = {'hardware_actions':False, 'physical_validation':False, 'families':rows}
    (output/'verification.json').write_text(json.dumps(report, indent=2, allow_nan=False), encoding='utf-8')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--bambu', action='store_true', help='Use installed local slicer; never upload or print')
    args = parser.parse_args()
    report = verify(args.output, bambu=args.bambu)
    raise SystemExit(0 if all(row.get('geometry_valid') for row in report['families']) else 1)
