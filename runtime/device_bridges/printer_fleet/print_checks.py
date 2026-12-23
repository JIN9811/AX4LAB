"""Local slicer checks only: no printer client, transport or saved-profile writes."""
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
    from experiments.support_free import matches
    if not matches(spec):
        check_support_override(spec, requirements['support_required'])
    return requirements


def prepare_prusa_support(stl, profile_path, spec, option_args):
    """Check an optional slicer's flat INI without activating a printer provider."""
    path = Path(profile_path)
    if not path.is_file():
        raise ValueError("Resolved Prusa process profile unavailable")
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string("[profile]\n" + path.read_text(encoding="utf-8-sig"))
        profile = dict(parser["profile"])
        layers = [v.partition("=")[2] for v in option_args if v.startswith("--layer-height=")]
        if len(set(layers)) > 1:
            raise ValueError("Conflicting layer heights")
        process = {
            "nozzle_diameter_mm": float(profile["nozzle_diameter"].split(",")[0]),
            "layer_height_mm": float(layers[0] if layers else profile["layer_height"]),
            "build_volume_mm": volume(profile["bed_shape"].split(","), profile["max_print_height"]),
            "material": profile["filament_type"].split(";")[0],
        }
    except (configparser.Error, KeyError, ValueError) as exc:
        raise ValueError("Invalid Prusa process profile") from exc
    return reassess(stl, spec, process), {"profile": profile, "profile_sha256": digest(profile)}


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
    from experiments.support_free import matches
    if matches(spec):
        mapped.update(enable_support="0", brim_type="no_brim", brim_width="0", raft_layers="0", skirt_loops="0")
        req["support_settings"] = {"enabled": False, "build_plate_only": False, "source": "reviewed_support_free_trial"}
    elif req['support_required']:
        mapped['support_threshold_angle'] = '45'
    path = Path(output_dir)/('process.support-'+digest(mapped)[:16]+'.json')
    path.write_text(json.dumps(mapped, indent=2), encoding='utf-8')
    resolved = {'machine':machine, 'process':mapped, 'filament':filament}
    return ';'.join(str(path) if p == process_path else p for p in paths), req, resolved


def completed_export(path,source,directory):
    """Recognize a complete native archive in a fresh slice directory after CLI shutdown.

    Some X2D CLI runs exit nonzero after export. Keep the native metadata
    only if the slicer's own successful manifest and raw plate agree.
    The ordinary print and final artifact checks must still run.
    """
    from hashlib import md5
    import zipfile
    from utils.printer_wait_timing import positive
    try:
        if path.parent!=directory or path.is_symlink() or not path.is_file():
            return {}
        manifest=directory/"result.json"
        raw=directory/"plate_1.gcode"
        if (manifest.is_symlink() or raw.is_symlink() or manifest.stat().st_size>1024**2
            or not 0<raw.stat().st_size<=128*1024**2
            or list(directory.glob("plate_*.gcode"))!=[raw]):
            return {}
        data=json.loads(manifest.read_bytes())
        plates=data["sliced_plates"]
        if (type(data["return_code"]) is not int or data["return_code"]!=0 or data["plate_index"]!=0
            or len(plates)!=1 or not positive(plates[0]["total_predication"])
            or len(plates[0]["objects"])!=1 or plates[0]["objects"][0]["name"]!=source.name):
            return {}
        name="Metadata/plate_1.gcode"
        with zipfile.ZipFile(path) as archive:
            entries=archive.namelist()
            required=[name,name+".md5","Metadata/project_settings.config",
                      "Metadata/plate_1.json","Metadata/slice_info.config"]
            if (any(entries.count(k)!=1 for k in required)
                or sum(entry.lower().endswith(".gcode") for entry in entries)!=1
                or any(archive.getinfo(k).file_size>4*1024**2 for k in required[1:])
                or archive.getinfo(name).file_size!=raw.stat().st_size
                or sum(item.file_size for item in archive.infolist())>1024**3
                or archive.testzip() is not None):
                return {}
            body=archive.read(name)
            if (body!=raw.read_bytes() or md5(body).hexdigest()!=archive.read(name+".md5").decode("ascii").strip().lower()
                or len(json.loads(archive.read("Metadata/plate_1.json"))["bbox_objects"])!=1
                or not isinstance(json.loads(archive.read("Metadata/project_settings.config")),dict)):
                return {}
        return {"ok":True,"artifact_path":str(path),"native_archive_preserved":True,
                "reason":"verified_native_export_before_cli_exit",
                "warning":str(plates[0].get("warning_message") or "")[:500]}
    except (OSError,ValueError,KeyError,IndexError,TypeError,AttributeError,RuntimeError,zipfile.BadZipFile):
        return {}
