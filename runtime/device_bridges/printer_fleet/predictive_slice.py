"""A local slice may be shared with one later bridge call, never submitted here."""
from copy import deepcopy
from pathlib import Path
import shutil
from time import monotonic

from experiments import support_free
from utils.printing_requirements import bind_requirements, digest, file_digest
from utils.specimen_placement import placement_from_payload
from utils.workcell_prediction import current
from .slicer_profiles import resolve_profile


def _launcher(runner):
    config = runner.config
    resolved = config.resolved_payload(repo_root=runner.repo_root, paths=runner.paths)
    target = resolved.get("resolved_executable_path")
    if not resolved.get("enabled") or not target or not config.auto_no_skirt_profile:
        return None

    def version(path):
        path = Path(path).resolve()
        stat = path.stat()
        return str(path), stat.st_ino, stat.st_size, stat.st_mtime_ns

    # The packaged launcher delegates to PATH or the local AppImage installation.
    # Invalidate both successful and failed predictions when the binary changes.
    signatures = [version(target)]
    if Path(target).name == "bambu-studio-wrapper":
        for name in ("bambu-studio", "BambuStudio", "bambu-studio.AppImage", "BambuStudio.AppImage"):
            location = shutil.which(name)
            if location:
                signatures.append(version(location))
                app = Path(location).resolve()
                if app.name == "AppRun" and (app.parent / "bin/bambu-studio").is_file():
                    signatures.append(version(app.parent / "bin/bambu-studio"))
                break
    return digest([resolved, signatures])


def _binding(runner, payload, args, launcher):
    # Never speculate on arbitrary CLI overrides. The ordinary bridge still handles them.
    if not launcher or args["extra_args"] or args["load_settings"] or args["load_filaments"]:
        return None
    presets = [resolve_profile(p) for p in runner._default_profile_sources()]
    saved = runner.memory_root / "printer_profile.json"
    return digest([args, payload.get("printer_profile_id"), payload["run_id"], payload["experiment_id"],
                   payload.get("cycle"), payload["runtime_mode"], file_digest(args["source_path"]),
                   support_free.matches(args["experiment_spec"]), runner.run_profile, str(runner.memory_root),
                   file_digest(saved) if saved.exists() else None, runner._print_start_settings(), presets,
                   launcher])


def _virtual_estimate(result, source):
    """Keep the CLI's real estimate while preserving the unknown physical removal status."""
    req = result.get("printing_requirements") or {}
    proof = req.get("slice_evidence") or {}
    if not (result.get("failure_code") == "PRINT_CHECK_NOT_PASSED" and req.get("stage") == "sliced"
            and req.get("printable") is None and req.get("reasons") == ["support_removal_unassessed"]
            and proof.get("extrusion_toolpath") is True and proof.get("support_toolpath") is True
            and proof.get("simulated") is False and req["geometry_sha256"] == file_digest(source)):
        return None
    from utils.printer_wait_timing import sliced_duration_seconds
    from utils.slicer_mass import sliced_mass_grams
    path = result["sliced_artifact_path"]
    if file_digest(path) != proof.get("artifact_sha256"):
        return None
    return dict(ok=True, status="sliced_for_simulation", virtual_only=True, will_publish=False,
                start_enabled=False, physical_print_ready=False, physical_failure_code=result["failure_code"],
                source_path=source, sliced_artifact_path=path, sha256=proof["artifact_sha256"],
                printing_requirements=req, estimated_print_time_sec=sliced_duration_seconds(path),
                estimated_mass_g=sliced_mass_grams(path), mass_source="sliced_artifact", print_time_source="sliced_artifact")


def slice_for(manager, payload, source_path, *, virtual=False, predict=False):
    data = current()
    cached = data.get("slice")
    if virtual and not cached:
        return None
    request = payload.get("print") if isinstance(payload.get("print"), dict) else {}
    args = dict(
        source_path=source_path,
        experiment_spec=payload.get("experiment_spec"),
        specimen_placement=placement_from_payload(payload),
        specimen_id=str(payload.get("specimen_id") or "bambu-specimen"),
        load_settings=request.get("load_settings") or payload.get("load_settings") or None,
        load_filaments=request.get("load_filaments") or payload.get("load_filaments") or None,
        extra_args=(payload["extra_args"] if isinstance(payload.get("extra_args"), list)
                    else request["extra_args"] if isinstance(request.get("extra_args"), list) else None),
        timeout_sec=payload.get("timeout_sec") or request.get("timeout_sec") or None,
    )
    runner = manager.slicer_runner()
    if cached or predict:
        try:
            launcher = _launcher(runner)
            failed = data.get("launcher_failures", {})
            if predict and launcher and failed.get(launcher, 0) > monotonic():
                data["report"]["slice_failure"] = "launcher_unavailable"
                return None
            key = _binding(runner, payload, args, launcher)
            if key and cached and cached[0] == key:
                result = cached[1]
                if ((virtual or not result.get("virtual_only"))
                        and file_digest(result["sliced_artifact_path"]) == result["sha256"]):
                    data["report"]["slice_reused"] = True
                    return {**deepcopy(result), "prepared_during_transfer": True}
            if predict:
                report = data["report"]
                if not key:
                    report["slice_failure"] = "slicer_unavailable" if not launcher else "explicit_cli_options"
                    return None
                result = runner.slice(**args)
                if (payload["runtime_mode"] == "test" and not result.get("ok")
                        and (payload.get("test_printer_transport") == "virtual"
                             or payload.get("printer_test_path") == "virtual_bridge")):
                    result = _virtual_estimate(result, source_path) or result
                if not (result.get("ok") is True and result.get("status") in
                        {"sliced_not_published", "sliced_for_simulation"}):
                    code = report["slice_failure"] = result.get("failure_code") or "slice_failed"
                    if (code == "BAMBU_STUDIO_SLICE_EXEC_FAILED" or
                            code == "BAMBU_STUDIO_SLICE_FAILED" and result.get("returncode") in (126, 127)):
                        # Skip only speculative launches, never the normal dispatch or a part-specific failure.
                        failed[launcher] = monotonic() + 300
                    return None
                if (file_digest(result["sliced_artifact_path"]) != result["sha256"]
                        or _binding(runner, payload, args, _launcher(runner)) != key):
                    report["slice_failure"] = "inputs_or_artifact_changed"
                    return None
                result["estimated_material_g"] = result.get("estimated_mass_g")
                report.update(slice_status=result["status"], estimated_print_time_sec=result.get("estimated_print_time_sec"),
                              estimated_material_g=result["estimated_material_g"])
                data["slice"] = (key, deepcopy(result))
                return result
        except (OSError, KeyError, ValueError, TypeError, AttributeError):
            if predict:
                raise
    if not virtual:
        return runner.slice(**args)
    return None


def prepare_slice(manager, state, geometry):
    """Use only the configured CLI. Do not enter admission, transport or finish preparation."""
    from .bridge import printer_run_scope
    from .instances import LAN
    spec = geometry["spec"]
    profile = manager.config.profile(spec["printer_profile_id"])
    if profile.protocol != LAN or not profile.enabled:
        return None
    scoped = manager.for_profile(profile)
    reviewed = geometry["reviewed_printer"]
    if reviewed and reviewed[1] != profile.profile_id:
        return None
    scoped._run_profile = reviewed[2] if reviewed else {}
    stl = geometry["geometry_result"]["stl_path"]
    payload = bind_requirements({**spec, "experiment_spec": spec, "stl_path": stl, "run_id": state.run_id,
                                 "experiment_id": state.experiment_id, "cycle": state.loop_count,
                                 "runtime_mode": state.mode.value})
    if scoped._bambu_source_path(payload) != stl:
        return None
    with printer_run_scope(state, reviewed):
        return slice_for(scoped, payload, stl, predict=True)
