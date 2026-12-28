"""Durable single-host Design workspace; expensive work uses the existing CPU pool."""
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
import re
import threading
import uuid
from urllib.parse import urlencode

from .agent_inputs import MIN_FINAL_RESOLUTION, agent_handoff_error
from .catalog import DesignCatalog
from .contracts import geometry_input_contract
from .domains import DomainRegistry
from .engine import normalize_request, request_sha256, describe_request
from .jobs import TERMINAL, contained, verify_receipt
from .profiles import DesignError, Store, review_pending


class DesignService:
    def __init__(self, memory_root, artifact_root, *, catalog=None, executor=None, max_pending=2, print_checker=None):
        if type(max_pending) is not int or not 1 <= max_pending <= 2:
            raise ValueError('Design supports one active and at most one queued job')
        self.catalog = catalog or DesignCatalog()
        self._domains = DomainRegistry(self.catalog)
        self.store = Store(Path(memory_root)/'design_workspace')
        self.artifact_root = Path(artifact_root).absolute()/'design_workspace'
        self.executor = executor
        self.print_checker = print_checker
        self.print_stores = {}
        self.print_lock = threading.Lock()
        self.max_pending = max_pending
        self.lock = threading.RLock()
        self.condition = threading.Condition(self.lock)
        self.closed = False
        self.active = None
        self.cancellations = {}
        data = deepcopy(self.store.data)
        for job in data['jobs'].values():
            if job['state'] not in TERMINAL:
                job.update(state='interrupted', error={'code':'interrupted', 'message':'Host stopped; explicit new submission required'})
                job.pop('receipt', None)
        if data != self.store.data:
            self.store.save(data)
        self.thread = threading.Thread(target=self._run, name='design-job-coordinator', daemon=True)
        self.thread.start()

    def _lookup(self, kind, identity):
        try:
            return self.store.data[kind][identity]
        except (KeyError, TypeError):
            raise DesignError('not_found', 'Design item not found') from None

    @staticmethod
    def _revision(item, revision):
        if type(revision) is not int or revision != item['revision']:
            raise DesignError('revision_conflict', 'Stale or invalid revision')

    def _module(self, module_id):
        record = next((r for r in self.catalog.modules if r['id'] == module_id), None)
        if record is None:
            raise DesignError('module_unavailable', 'Module unavailable')
        return record

    def modules(self):
        with self.lock:
            return [dict(deepcopy(r['descriptor']), domain_package=self._domains.reference(r['id']),
                state=deepcopy(self.store.data['modules'].get(r['id'],
                {'enabled':True, 'revision':1})), icon_url=f"/api/design/modules/{r['id']}/icon") for r in self.catalog.modules]

    def domains(self):
        with self.lock:
            return {'domains': self._domains.packages(), 'errors': deepcopy(self._domains.errors)}

    def domain(self, module_id):
        with self.lock:
            self._module(module_id)
            package = self._domains.package(module_id)
            if not package:
                raise DesignError('not_found', 'Domain package unavailable')
            return package

    def geometries(self, module_id):
        with self.lock:
            self._module(module_id)
            return [deepcopy(r['descriptor']) for (m, _), r in self.catalog.geometries.items() if m == module_id]

    def icon(self, module_id):
        with self.lock:
            record = self._module(module_id)
            return contained(record['root'], record['icon_path'])

    def contract(self, module_id, geometry_id, representation=None):
        with self.lock:
            self._module(module_id)
            record = self.catalog.geometries.get((module_id, geometry_id))
            if record is None:
                raise DesignError('not_found', 'Geometry unavailable')
            try:
                result = geometry_input_contract(self.catalog, record, representation)
                result['domain_package'] = self._domains.for_spec(result['request_template'])
                return result
            except (ValueError, TypeError, KeyError) as exc:
                raise DesignError('invalid_request', str(exc)) from exc

    def refresh(self):
        with self.lock:
            self.catalog = DesignCatalog(self.catalog.root)
            self._domains = DomainRegistry(self.catalog)
            return {'modules':self.modules(), 'errors':deepcopy(self.catalog.errors + self._domains.errors)}

    def module_state(self, module_id, *, enabled=None, revision=None):
        with self.lock:
            self._module(module_id)
            current = self.store.data['modules'].get(module_id, {'enabled':True, 'revision':1})
            if enabled is None:
                return deepcopy(current)
            self._revision(current, revision)
            if type(enabled) is not bool:
                raise DesignError('invalid_request', 'enabled must be boolean')
            data = deepcopy(self.store.data)
            data['modules'][module_id] = {'enabled':enabled, 'revision':current['revision']+1}
            self.store.save(data)
            return deepcopy(data['modules'][module_id])

    def layout(self, request):
        return self.validate(request, layout_only=True)

    def validate(self, request, *, layout_only=False):
        with self.lock:
            try:
                normalized = normalize_request(request, self.catalog, check_sampling=not layout_only)
                record = self.catalog.resolve(normalized['module_id'], normalized['geometry_id'], normalized['provider_version'])
                description = describe_request(normalized, self.catalog, include_layout=layout_only)
            except (ValueError, TypeError, KeyError) as exc:
                raise DesignError('invalid_request', str(exc)) from exc
            if not self.module_state(normalized['module_id'])['enabled']:
                raise DesignError('module_disabled', 'Module disabled for new requests')
            return {'ok':True, 'request':normalized, 'request_sha256':request_sha256(normalized),
                    **({'geometry_validated':False} if layout_only else {}),
                    'source_fingerprint':record['source_fingerprint'],
                    'domain_package':self._domains.for_spec(normalized), **description}

    def _profile_payload(self, payload):
        if not isinstance(payload, dict) or set(payload) != {'name', 'request'}:
            raise DesignError('invalid_request', 'Profile requires name and request')
        name = payload['name']
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
            raise DesignError('invalid_request', 'Profile name must contain 1–120 characters')
        return {'name':name.strip(), 'request':self.validate(payload['request'])['request']}

    def create_profile(self, payload, *, sea_proposal=None):
        with self.lock:
            if sea_proposal:
                self.store.require_current()
            selection = sea_proposal['proposal_sha256'] if sea_proposal else None
            used = self.store.data.get('sea_drafts', {})
            if selection in used:
                existing = self.store.data['profiles'].get(used[selection])
                if (not existing or not review_pending(existing)
                        or request_sha256(existing['request']) != sea_proposal['request_sha256']):
                    raise DesignError('revision_conflict', 'The selected draft was edited or deleted')
                result = self.profile(existing['id'])
                if not result['available']:
                    raise DesignError('module_unavailable', 'The selected Design provider is unavailable')
                if existing['sea_proposal'] != sea_proposal:
                    # Only re-selection of the identical, reverified digest can supply an older draft's recipe.
                    legacy = {k:v for k,v in sea_proposal.items() if k not in {'origin_scope', 'study_options'}}
                    if existing['sea_proposal'] != legacy or not {'origin_scope', 'study_options'} <= sea_proposal.keys():
                        raise DesignError('revision_conflict', 'The original SEA proposal evidence changed')
                    data = deepcopy(self.store.data)
                    data['profiles'][existing['id']]['sea_proposal'] = deepcopy(sea_proposal)
                    self.store.save(data)
                    return self.profile(existing['id'])
                return result
            profile = dict(self._profile_payload(payload), id=uuid.uuid4().hex, revision=1)
            data = deepcopy(self.store.data)
            if sea_proposal:
                if request_sha256(profile['request']) != sea_proposal['request_sha256']:
                    raise DesignError('revision_conflict', 'The proposed geometry no longer matches its provider')
                profile['sea_proposal'] = deepcopy(sea_proposal)
                # Keep the claim after deletion so a delayed click cannot recreate a reviewed draft.
                data.setdefault('sea_drafts', {})[selection] = profile['id']
            data['profiles'][profile['id']] = profile
            self.store.save(data)
            return self.profile(profile['id'])

    def update_profile(self, profile_id, payload, revision):
        with self.lock:
            current = self._lookup('profiles', profile_id)
            self._revision(current, revision)
            profile = dict(self._profile_payload(payload), id=profile_id, revision=revision+1)
            if 'sea_proposal' in current:
                self.store.require_current()
                profile['sea_proposal'] = current['sea_proposal']
                if 'sea_observation' in current:
                    profile['sea_observation'] = current['sea_observation']
            data = deepcopy(self.store.data)
            data['profiles'][profile_id] = profile
            self.store.save(data)
            return self.profile(profile_id)

    def claim_sea_observation(self, profile_id, revision, proposal_sha256, receipt, *, recover=False):
        with self.lock:
            self.store.require_current()
            profile = self._lookup('profiles', profile_id)
            self._revision(profile, revision)
            if (review_pending(profile) or self.store.data.get('sea_drafts', {}).get(proposal_sha256) != profile_id
                    or profile.get('sea_proposal', {}).get('proposal_sha256') != proposal_sha256):
                raise DesignError('revision_conflict', 'The selected SEA profile changed')
            saved = profile.get('sea_observation')
            if recover:
                if saved == receipt:
                    return
                # Old receipts lack two content hashes. All pre-existing fields must replay identically.
                legacy = {k:v for k,v in receipt.items() if k != 'observation_sha256'}
                if receipt.get('next'):
                    legacy['next'] = {k:v for k,v in receipt['next'].items() if k != 'proposal_sha256'}
                if saved is None or saved != legacy:
                    raise DesignError('observation_conflict', 'The stored debit or decision differs from replay')
            elif saved is not None:
                raise DesignError('observation_conflict', 'This proposal already consumed an observation')
            data = deepcopy(self.store.data)
            data['profiles'][profile_id]['sea_observation'] = receipt
            self.store.save(data)

    def delete_profile(self, profile_id, revision, *, confirmed):
        with self.lock:
            self._revision(self._lookup('profiles', profile_id), revision)
            if confirmed is not True:
                raise DesignError('invalid_request', 'Please confirm profile deletion')
            data = deepcopy(self.store.data)
            del data['profiles'][profile_id]
            self.store.save(data)

    def profile(self, profile_id):
        with self.lock:
            result = deepcopy(self._lookup('profiles', profile_id))
            if 'sea_proposal' in result:
                result['review_pending'] = review_pending(result)
            try:
                # Present migrated controls without silently rewriting saved revisions.
                result['request'] = self.validate(result['request'])['request']
                request = result['request']
                record = self.catalog.resolve(request['module_id'], request['geometry_id'], request['provider_version'])
                if (not review_pending(result) and request['quality'] == 'final' and request['resolution'] >= MIN_FINAL_RESOLUTION
                        and not agent_handoff_error(self.catalog, record, self.store.data['modules'])):
                    result['planning_url'] = '/live?' + urlencode({
                        'design_profile_id': result['id'], 'design_profile_revision': result['revision']})
                result['available'] = True
            except DesignError as exc:
                result.update(available=False, unavailable_reason=str(exc))
            return result

    def profiles(self):
        with self.lock:
            return [self.profile(key) for key in self.store.data['profiles']]

    def submit(self, request, *, idempotency_key):
        with self.condition:
            if self.closed:
                raise DesignError('unavailable', 'Design workspace is shutting down')
            if not isinstance(idempotency_key, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', idempotency_key):
                raise DesignError('invalid_request', 'Invalid idempotency key')
            # Exact raw retry remains recoverable even if its accepted provider was removed.
            existing = next((j for j in self.store.data['jobs'].values() if j['idempotency_key'] == idempotency_key), None)
            if existing and request == existing['submitted_request']:
                return self.job(existing['id'])
            validated = self.validate(request)
            if existing:
                if validated['request'] != existing['request']:
                    raise DesignError('idempotency_conflict', 'Conflicting idempotency key')
                return self.job(existing['id'])
            if validated['request']['quality'] != 'final' or validated['request']['resolution'] < 96:
                raise DesignError('invalid_request', 'New Design jobs require final quality and resolution >= 96')
            if self.executor is None:
                from utils.compute_pool import compute_enabled
                if not compute_enabled():
                    raise DesignError('compute_unavailable', 'CPU pool is not configured')
            pending = sum(j['state'] not in TERMINAL for j in self.store.data['jobs'].values())
            # A cancelled worker still occupies the active numerical slot until it returns.
            if self.active and self.store.data['jobs'][self.active]['state'] in TERMINAL:
                pending += 1
            if pending >= self.max_pending:
                raise DesignError('queue_full', 'Design job queue is full')
            job = {key:value for key, value in validated.items() if key != 'ok'}
            record = self.catalog.resolve(job['request']['module_id'], job['request']['geometry_id'], job['request']['provider_version'])
            job['expected_artifacts'] = ['stl', *record['descriptor'].get('auxiliary_outputs', [])]
            if job['request'].get('boundary_cleanup'):
                job['expected_artifacts'].append('original_stl')
            job.update(id=uuid.uuid4().hex, state='queued', idempotency_key=idempotency_key,
                       created_sequence=1 + max((j.get('created_sequence', 0) for j in self.store.data['jobs'].values()), default=0),
                       submitted_request=deepcopy(request), catalog_root=str(self.catalog.root))
            data = deepcopy(self.store.data)
            data['jobs'][job['id']] = job
            self.store.save(data)
            self.condition.notify_all()
            return self.job(job['id'])

    def job(self, job_id):
        with self.lock:
            result = deepcopy(self._lookup('jobs', job_id))
            for key in ('catalog_root', 'submitted_request', 'idempotency_key'):
                result.pop(key, None)
            if result['state'] == 'succeeded':
                result['artifact_urls'] = {key:f'/api/design/jobs/{job_id}/artifacts/{key}' for key in result['receipt']['artifacts']}
            return result

    def _ordered_jobs(self):
        return sorted(self.store.data['jobs'].values(),
                      key=lambda job: (job.get('created_sequence', 0), job['id']), reverse=True)

    def jobs(self):
        with self.lock:
            return [self.job(job['id']) for job in self._ordered_jobs()]

    def job_page(self, limit, offset):
        """Build a bounded display list without copying completed receipts."""
        with self.lock:
            ordered = self._ordered_jobs()
            rows = []
            for job in ordered[offset:offset + limit]:
                row = {key: deepcopy(job[key]) for key in ('id', 'state', 'error') if key in job}
                row['request'] = {key: job['request'][key] for key in
                                  ('module_id', 'geometry_id', 'representation', 'quality', 'resolution')}
                if job['state'] == 'succeeded':
                    row['artifact_urls'] = {'stl': f"/api/design/jobs/{job['id']}/artifacts/stl"}
                    row['grid_shape'] = deepcopy(job['receipt'].get('provider_metadata', {}).get('grid_shape'))
                rows.append(row)
            return {'jobs': rows, 'total': len(ordered)}

    def cancel(self, job_id):
        with self.condition:
            job = self._lookup('jobs', job_id)
            if job['state'] not in TERMINAL:
                data = deepcopy(self.store.data)
                data['jobs'][job_id]['state'] = 'cancelled'
                self.store.save(data)
                if job_id in self.cancellations:
                    self.cancellations[job_id].set()
                self.condition.notify_all()
            return self.job(job_id)

    def artifact(self, job_id, artifact_id):
        with self.lock:
            job = self._lookup('jobs', job_id)
            from .jobs import ARTIFACTS
            if job['state'] != 'succeeded' or artifact_id not in job.get('expected_artifacts', ['stl']) or artifact_id not in ARTIFACTS:
                raise DesignError('not_found', 'Artifact not available')
            snapshot = deepcopy(job)
        # Completed jobs are immutable. Large STL digests must not hold up polling.
        stl = verify_receipt(snapshot, self.artifact_root/job_id, snapshot['receipt'])
        return stl.parent / ARTIFACTS[artifact_id][0]

    def printer_profiles(self):
        if self.print_checker is None: return []
        return self.print_checker.profiles()

    def print_checks(self, job_id, *, profile_id=None, idempotency_key=None):
        from .print_checks import PrintCheckStore
        stl = self.artifact(job_id, 'stl')
        with self.lock:
            store = self.print_stores.setdefault(job_id, PrintCheckStore(stl.parent.parent/'print_checks', self.print_checker))
        if profile_id is None: return store.results(stl)
        with self._inspection_slot():
            return store.check(stl, profile_id, idempotency_key)

    def thickness(self, job_id, minimum_mm):
        from utils.compute_pool import compute_submit
        with self._inspection_slot():
            stl = self.artifact(job_id, 'stl')
            expected = self.job(job_id)['receipt']['artifacts']['stl']['sha256']
            # Binary STL: header plus 50 bytes per triangle. Bound the ray index.
            from mcp_tools.mesh_quality import PRINTABILITY_FACE_LIMIT
            if stl.stat().st_size > 84 + 50 * PRINTABILITY_FACE_LIMIT:
                raise DesignError('invalid_request', f'Thickness sampling supports up to {PRINTABILITY_FACE_LIMIT:,} triangles')
            submit = self.executor.submit if self.executor is not None else compute_submit
            try:
                future, _ = submit('geometry.wall_sample',
                                   {'stl_path': str(stl), 'minimum_mm': minimum_mm}, timeout=300)
                result = future.result()
            except (RuntimeError, OSError, ValueError, FutureTimeout) as exc:
                raise DesignError('inspection_unavailable', 'Thickness sampling unavailable') from exc
            if result.get('stl_sha256') != expected:
                raise DesignError('artifact_mismatch', 'Could not verify sampled STL')
            return result

    @contextmanager
    def _inspection_slot(self):
        if not self.print_lock.acquire(blocking=False): raise DesignError('queue_full', 'Another check is running')
        try:
            with self.lock:
                if self.active is not None: raise DesignError('queue_full', 'Wait for geometry generation')
            yield
        finally:
            with self.condition:
                self.print_lock.release()
                self.condition.notify_all()

    def _run(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.closed or (
                    not self.print_lock.locked() and any(j['state'] == 'queued' for j in self.store.data['jobs'].values())))
                if self.closed:
                    return
                job = deepcopy(next(j for j in self.store.data['jobs'].values() if j['state'] == 'queued'))
                self.active = job['id']
                cancelled = self.cancellations[job['id']] = threading.Event()
            root = self.artifact_root/job['id']
            try:
                with self.lock:
                    if self.store.data['jobs'][job['id']]['state'] == 'cancelled':
                        continue
                    data = deepcopy(self.store.data)
                    data['jobs'][job['id']]['state'] = 'running'
                    self.store.save(data)
                contained(self.artifact_root, root/'result')
                payload = {'request':job['request'], 'identity':{'job_id':job['id']},
                    'source_fingerprint':job['source_fingerprint'], 'catalog_root':job['catalog_root'],
                    'output_dir':str(root/'result')}
                if self.executor is None:
                    from utils.compute_pool import compute_submit
                    submit = compute_submit
                else:
                    submit = self.executor.submit
                future, _ = submit('geometry.design_generate', payload, timeout=300, cancellation=cancelled)
                while True:
                    try:
                        receipt = future.result(timeout=.1)
                        break
                    except FutureTimeout:
                        if future.done():
                            # Completion can race the polling timeout. Retrieve the
                            # actual result (or worker exception), not the poll error.
                            receipt = future.result()
                            break
                        if self.closed:
                            raise DesignError('interrupted', 'Workspace shut down')
                verify_receipt(job, root, receipt)
                with self.lock:
                    if self.store.data['jobs'][job['id']]['state'] == 'cancelled':
                        self._discard_receipt(root)
                    else:
                        data = deepcopy(self.store.data)
                        data['jobs'][job['id']].update(state='succeeded', receipt=receipt)
                        self.store.save(data)
            except Exception as exc:
                self._discard_receipt(root)
                with self.lock:
                    data = deepcopy(self.store.data)
                    current = data['jobs'][job['id']]
                    if current['state'] != 'cancelled':
                        message = ('Geometry computation timed out' if isinstance(exc, TimeoutError)
                                   else 'Artifact I/O failed' if isinstance(exc, OSError) else str(exc))
                        for private in (str(self.artifact_root), str(self.store.path.parent), job['catalog_root']):
                            message = message.replace(private, '[private]')
                        current.update(state='failed', error={'code':getattr(exc, 'code', 'job_failed'), 'message':message[:1000]})
                        current.pop('receipt', None)
                    try:
                        self.store.save(data)
                    except DesignError:
                        # Fail closed in memory. Old durable running state becomes interrupted on restart.
                        self.store.data = data
            finally:
                with self.condition:
                    self.active = None
                    self.cancellations.pop(job['id'], None)
                    self.condition.notify_all()

    def _discard_receipt(self, root):
        try:
            contained(self.artifact_root, root/'result/receipt.json').unlink(missing_ok=True)
        except (OSError, DesignError):
            pass  # Never expose a non-successful job, even when disk cleanup fails.

    def shutdown(self):
        with self.condition:
            self.closed = True
            for event in self.cancellations.values():
                event.set()
            self.condition.notify_all()
        self.thread.join(timeout=2)
