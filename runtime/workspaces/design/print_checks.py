"""Immutable, bounded slice-only evidence. This module cannot dispatch device tools."""
from dataclasses import asdict, replace
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import threading
import uuid
from .profiles import DesignError
from .jobs import contained
from utils.printing_requirements import digest, file_digest, initial_requirements


class PrintCheckStore:
    def __init__(self, root, checker):
        self.root, self.checker = Path(root), checker
        self.lock = threading.Lock()

    def check(self, stl, profile_id, idempotency_key):
        if self.checker is None: raise DesignError('unavailable', 'Local slicing unavailable')
        if profile_id not in {p['id'] for p in self.checker.profiles()}:
            raise DesignError('not_found', 'Printer profile unavailable')
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', idempotency_key):
            raise DesignError('invalid_request', 'Invalid idempotency key')
        if not self.lock.acquire(blocking=False): raise DesignError('queue_full', 'Print check already running')
        try:
            fingerprint = self.checker.fingerprint(profile_id)
            identity = {'geometry_sha256':file_digest(stl), 'profile_id':profile_id, 'profile_fingerprint':fingerprint}
            key = digest(idempotency_key)
            self.root.mkdir(parents=True, exist_ok=True)
            record_path = contained(self.root, self.root/(key+'.json'))
            if record_path.exists():
                record = json.loads(record_path.read_text())
                if record['identity'] != identity:
                    raise DesignError('revision_conflict', 'Geometry/profile changed; submit a new check')
                return record
            output = contained(self.root, self.root/uuid.uuid4().hex)
            result = self.checker(stl, profile_id, output)
            if self.checker.fingerprint(profile_id) != fingerprint or file_digest(stl) != identity['geometry_sha256']:
                raise DesignError('revision_conflict', 'Geometry/profile changed during slicing')
            record = {'id':key, 'identity':identity, 'created_at':datetime.now(timezone.utc).isoformat(), 'result':result}
            with record_path.open('x', encoding='utf-8') as stream:
                json.dump(record, stream, indent=2, allow_nan=False)
            return record
        except DesignError:
            raise
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise DesignError('unavailable', str(exc)) from exc
        finally:
            self.lock.release()

    def results(self, stl):
        records = []
        sha256 = None
        for path in sorted(self.root.glob('*.json'), key=lambda p:p.stat().st_mtime, reverse=True)[:20]:
            try:
                record = json.loads(contained(self.root,path).read_text())
                if not isinstance(record, dict):
                    continue
            except (ValueError, OSError):
                continue
            try:
                if sha256 is None:
                    sha256 = file_digest(stl)
                current = bool(self.checker and record['identity']['geometry_sha256'] == sha256
                    and record['identity']['profile_fingerprint'] == self.checker.fingerprint(record['identity']['profile_id']))
            except (OSError, ValueError, KeyError, TypeError): current = False
            records.append({**record, 'current':current})
        return records


class LocalPrintChecker:
    """Use only existing local runners, never PrinterManager/Workflow (which connect)."""
    def __init__(self, paths): self.paths = paths

    def config(self):
        from utils.config_loader import load_all_configs
        from device_bridges.printer_fleet.bridge import BambuBridgeConfig
        cfg = load_all_configs(self.paths.runtime_root/'configs', paths=self.paths)
        return cfg, BambuBridgeConfig.from_devices_config(cfg.get('devices', {}), paths=self.paths)

    def profiles(self):
        _, config = self.config()
        return [{'id':p.profile_id, 'label':p.label} for p in config.profiles.values()
                if p.provider in {'bambulab_x2d', 'prusa_mk4s'}]

    def runner(self, profile_id, output):
        from device_bridges.printer_fleet.bridge import BambuStudioSlicerRunner
        from device_bridges.printer_fleet.providers.prusa import PrusaBridgeConfig, PrusaSlicerRunner
        cfg, config = self.config()
        profile = config.profiles[profile_id]
        if profile.provider == 'bambulab_x2d':
            runner = BambuStudioSlicerRunner(replace(config.slicer, output_dir=str(output)), paths=self.paths)
        elif profile.provider == 'prusa_mk4s':
            prusa = PrusaBridgeConfig.from_devices_config(cfg.get('devices', {}), paths=self.paths)
            runner = PrusaSlicerRunner(replace(prusa.slicer, output_dir=str(output)), paths=self.paths)
        else: raise ValueError('Unsupported slicer provider')
        return profile.provider, runner

    def fingerprint(self, profile_id):
        provider, runner = self.runner(profile_id, self.paths.artifact_root/'design_print_checks')
        profiles = []
        if provider == 'bambulab_x2d':
            from device_bridges.printer_fleet.slicer_profiles import resolve_profile
            for key, default in [('machine','machine/Bambu Lab X2D 0.4 nozzle.json'),
                    ('process','process/0.20mm Standard @BBL X2D.json'),
                    ('filament','filament/Bambu PLA Basic @BBL X2D 0.4 nozzle.json')]:
                path = runner._resolve_bambu_profile(getattr(runner.config, 'default_'+key+'_profile'), 'system/BBL/'+default)
                profiles.append(resolve_profile(path) if path else None)
        else:
            path = Path(runner._profile_path(profile_id, ''))
            profiles.append(file_digest(path) if path.is_file() else None)
        saved = self.paths.memory_root/'prusa_print_profile.json'
        config = asdict(runner.config); config.pop('paths', None)
        return digest({'config':config, 'profiles':profiles, 'saved':file_digest(saved) if saved.exists() else None})

    def __call__(self, stl, profile_id, output):
        provider, runner = self.runner(profile_id, output)
        spec = {'printing_requirements':initial_requirements(stl)}
        if provider == 'bambulab_x2d':
            return runner.slice(stl, specimen_id='print-check', auto_orient=False, experiment_spec=spec)
        return runner.slice(stl, specimen_id='print-check', simulate=False, printer_profile=profile_id, experiment_spec=spec)
