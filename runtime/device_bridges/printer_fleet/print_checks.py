"""Local slicer checks only: no printer client, transport or saved-profile writes."""
from copy import deepcopy
import configparser
import json
from pathlib import Path
from mcp_tools.printability import assess_mesh_printability
from utils.printing_requirements import bind_requirements, check_support_override, digest
from .slicer_profiles import resolve_profile, support_process_profile


def scalar(value):
    return value[0] if isinstance(value, list) and value else value


def volume(area, height):
    points = [tuple(float(v) for v in p.split('x')) for p in area]
    if len(points) < 3 or any(len(p) != 2 for p in points):
        raise ValueError('Missing printer bed envelope')
    return [max(p[i] for p in points)-min(p[i] for p in points) for i in (0,1)] + [float(height)]


def reassess(stl, spec, process):
    bind_requirements({'stl_path':str(stl), 'experiment_spec':spec})
    process['minimum_feature_size_mm'] = max(float(spec.get('minimum_feature_size_mm', .4)),
                                            float(process['nozzle_diameter_mm']))
    process['max_unsupported_overhang_deg'] = 45.
    process['support_removal_verified'] = spec.get('support_removal_verified')
    requirements = assess_mesh_printability(stl, process)
    if requirements['printable'] is False or requirements['support_required'] is None:
        raise ValueError('Print process preflight: '+', '.join(requirements['reasons']))
    check_support_override(spec, requirements['support_required'])
    return requirements


def prepare_bambu_support(stl, output_dir, load_settings, load_filaments, spec):
    paths = str(load_settings or '').split(';')
    settings = [(path, resolve_profile(Path(path))) for path in paths if path]
    machines = [value for _,value in settings if value.get('type') == 'machine']
    processes = [(path,value) for path,value in settings if value.get('type') == 'process']
    filaments = [resolve_profile(Path(path)) for path in str(load_filaments or '').split(';') if path]
    if len(machines) != 1 or len(processes) != 1 or len(filaments) != 1:
        raise ValueError('Print check requires one resolved machine, process and filament profile')
    machine, (process_path, process), filament = machines[0], processes[0], filaments[0]
    req = reassess(stl, spec, dict(nozzle_diameter_mm=float(scalar(machine['nozzle_diameter'])),
        layer_height_mm=float(scalar(process['layer_height'])),
        build_volume_mm=volume(machine['printable_area'], machine['printable_height']),
        material=scalar(filament['filament_type'])))
    mapped = support_process_profile(process, req)
    if req['support_required']: mapped['support_threshold_angle'] = '45'
    path = Path(output_dir)/('process.support-'+digest(mapped)[:16]+'.json')
    path.write_text(json.dumps(mapped, indent=2), encoding='utf-8')
    resolved = {'machine':machine, 'process':mapped, 'filament':filament}
    return ';'.join(str(path) if p == process_path else p for p in paths), req, resolved


def prepare_prusa_support(stl, profile_path, spec, option_args):
    path = Path(profile_path)
    if not path.is_file(): raise ValueError('Resolved Prusa process profile unavailable')
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string('[profile]\n'+path.read_text(encoding='utf-8-sig'))
    profile = dict(parser['profile'])
    layer = next((arg.split('=',1)[1] for arg in option_args if arg.startswith('--layer-height=')), profile.get('layer_height'))
    req = reassess(stl, spec, dict(nozzle_diameter_mm=float(profile['nozzle_diameter'].split(',')[0]),
        layer_height_mm=float(layer), build_volume_mm=volume(profile['bed_shape'].split(','), profile['max_print_height']),
        material=profile['filament_type'].split(';')[0]))
    return req, {'profile':profile, 'profile_sha256':digest(profile)}
