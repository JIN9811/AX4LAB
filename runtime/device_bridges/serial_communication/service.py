"""Shared QM/CAS serial sessions with identity-pinned connection restoration."""
from copy import deepcopy
import errno
import json
import math
import os
from pathlib import Path
import re
import threading
import time

from .catalog import ModuleCatalog
from .errors import SerialError
from .profiles import ProfileStore
from .recording import Recording
from .session import Session
from .transport import enumerate_ports, open_transport


def _restore_errno(exc):
    """Unwrap the transport and pySerial errors without publishing their text."""
    for _ in range(6):
        if exc is None:
            break
        number = getattr(exc, 'errno', None)
        if type(exc).__module__ == 'termios' and exc.args:
            number = exc.args[0]
        if type(number) is int and number > 0:
            return number
        exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
    return None


class SerialService:
    def __init__(self, config_path, log_root, *, catalog_root=None, port_provider=None, transport_factory=None,
                 restore_interval_s=1.):
        self.catalog = ModuleCatalog(catalog_root)
        self.store = ProfileStore(config_path)
        self.log_root = Path(log_root)
        self.port_provider = port_provider or enumerate_ports
        self.transport_factory = transport_factory or open_transport
        self.sessions = {}
        self.lock = threading.RLock()
        self.restore_state = {}
        self.restore_stop = threading.Event()
        self.restore_thread = None
        if restore_interval_s is not None:
            self.restore_thread = threading.Thread(target=self._restore_loop,
                args=(restore_interval_s,), name='serial-restore', daemon=True)
            self.restore_thread.start()

    @staticmethod
    def _restorable(profile):
        # Reopen known measurement devices only after an explicit connection,
        # using the saved USB identity and settings revision, never just ttyUSBn.
        return (profile['module_id'] in {'qm_indicator', 'cas_mwii_plus'}
                and str(profile['settings'].get('device_id', '')).startswith('usb:'))

    def _restore_loop(self, interval):
        while not self.restore_stop.wait(interval):
            try:
                self.restore_once()
            except Exception:
                # A corrupt config or failed OS enumeration must not kill the
                # recovery loop, mutate the original settings, or affect tests.
                continue

    def restore_once(self, *, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            if self.restore_stop.is_set():
                return
            for p in self.store.list():
                intent = p.get('auto_restore') or {}
                if not intent.get('enabled') or not self._restorable(p):
                    continue
                identity = p['id']
                state = self.restore_state.setdefault(identity, {'attempts': 0})
                if (intent.get('revision') != p['revision']
                        or intent.get('device_id') != p['settings'].get('device_id')):
                    state['state'] = 'settings_changed'
                    continue
                session = self.sessions.get(identity)
                if session and session.state == 'connected':
                    # CAS sends weight only after P. An old (or absent) sample
                    # is normal between requests, not evidence of a dead port.
                    # Reader I/O errors still enter the recovery path below.
                    if p['module_id'] == 'cas_mwii_plus':
                        state.update(state='connected', failures=0)
                        continue
                    snapshot = session.snapshot()
                    age = snapshot.get('age_s')
                    grace = max(5., 2*float(p['settings']['stale_after_s']))
                    if ((age is not None and age <= grace)
                            or (age is None and now-state.get('connected_at', now) <= grace)):
                        state.update(state='connected', failures=0)
                        continue
                if now < state.get('next_attempt', 0):
                    continue
                state['attempts'] = state.get('attempts', 0)+1
                try:
                    if session is not None:
                        if session.state == 'connected':
                            state['failures'] = state.get('failures', 0)+1
                        session.close()
                    self.connect(identity, _restoring=True)
                    state.update(state='connected', last_restored_at=time.time())
                except Exception as exc:
                    failures = state.get('failures', 0)+1
                    number = _restore_errno(exc)
                    state.update(state='waiting_for_device', failures=failures,
                        last_error=exc.code if isinstance(exc, SerialError) else type(exc).__name__,
                        last_errno=number, last_errno_name=errno.errorcode.get(number),
                        last_error_at=time.time())
                delay = min(30., 2. ** min(state.get('failures', 0)+1, 5))
                state['next_attempt'] = now+delay

    def cached_planning_connections(self):
        """Inspect only host-owned open sessions and never request another measurement."""
        if self.transport_factory is not open_transport:
            return []
        with self.lock:
            if not self.sessions:
                return []
            if len(self.sessions) > 64:
                raise SerialError('planning_limit', 'Too many retained serial sessions')
            saved = {profile['id']: profile for profile in self.store.list()}
            rows = []
            for identity, session in self.sessions.items():
                profile = saved.get(identity)
                with session.cv:
                    if (not profile or profile['revision'] != session.profile['revision']
                            or profile['module_id'] != session.descriptor.get('id') or session.state != 'connected'
                            or session.transport_closed or session.stop.is_set()):
                        continue
                    sample = session.measurement or {}
                    received = sample.get('received_at')
                    if (sample.get('valid') is not True or type(received) not in (int, float)
                            or not 0 <= time.time() - received < profile['settings']['stale_after_s']):
                        continue
                    declared = {channel['key'] for channel in session.descriptor['channels']}
                    channels = sorted(key for key, value in sample.get('values', {}).items() if key in declared
                                      and type(value) in (int, float) and math.isfinite(value))
                    if channels:
                        rows.append({'binding': session.id, 'revision': profile['revision'], 'device': profile['module_id'],
                                     'channels': channels, 'capabilities': sorted(session.descriptor['capabilities'])})
            return rows

    def profiles(self):
        result = self.store.list()
        ids = {m['id'] for m in self.catalog.list()}
        for p in result:
            p['module_available'] = p['module_id'] in ids
        return result

    def ports(self):
        ports = deepcopy(self.port_provider())
        with self.lock:
            for p in ports:
                for identity,s in self.sessions.items():
                    if s.state=='connected' and self._same_port(p,s.profile['settings']):
                        p.update(available=False, availability='owned', owner_profile_id=identity)
        return ports

    @staticmethod
    def _same_port(a,b):
        return ((a.get('device_id') and a.get('device_id')==b.get('device_id')) or
                os.path.realpath(a['port'])==os.path.realpath(b['port']))

    def _validated(self, data, old=None):
        module_id = data.get('module_id', (old or {}).get('module_id'))
        if old and module_id != old['module_id']:
            raise SerialError('invalid_config','Create a new profile to change module')
        descriptor = self.catalog.get(module_id).descriptor
        name = data.get('name',(old or {}).get('name',descriptor['label']))
        if not isinstance(name,str) or not 1<=len(name.strip())<=100:
            raise SerialError('invalid_config','Name must contain 1–100 characters')
        patch = data.get('settings',{})
        if not isinstance(patch,dict):
            raise SerialError('invalid_config','Settings must be an object')
        allowed = set(descriptor['defaults'])
        if set(patch)-allowed:
            raise SerialError('invalid_config','Unknown settings field')
        settings = {**descriptor['defaults'], **(old or {}).get('settings',{}), **patch}
        for f in descriptor['fields']:
            value = settings[f['key']]
            if f['type']=='select' and value not in f['options']:
                raise SerialError('invalid_config',f"Invalid {f['label']}")
            if f['type']=='number' and (isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not f['min']<=value<=f['max']):
                raise SerialError('invalid_config',f"Invalid {f['label']}")
        if not isinstance(settings['port'],str) or len(settings['port'])>512:
            raise SerialError('invalid_config','Invalid port')
        if 'port' in patch and settings['port']:
            matches = [p for p in self.port_provider() if p['port']==settings['port'] or p.get('stable_path')==settings['port']]
            if len(matches)==1:
                previous = (old or {}).get('settings',{})
                if (settings['port']==previous.get('port') and previous.get('device_id')
                        and matches[0].get('device_id')!=previous['device_id']):
                    raise SerialError('port_identity_changed','A different device now uses this port; create a new profile for it')
                settings['device_id'] = matches[0].get('device_id')
                settings['stable_path'] = matches[0].get('stable_path',matches[0]['port'])
            elif not old or settings['port'] != old['settings']['port']:
                raise SerialError('port_unavailable','Choose a detected port')
        elif 'port' in patch and not settings['port']:
            settings.pop('device_id',None)
            settings.pop('stable_path',None)
        return {'name':name.strip(),'module_id':module_id,'settings':settings}

    def create_profile(self,data):
        with self.lock:
            return self.store.create(self._validated(data))

    def update_profile(self,identity,data,revision):
        with self.lock:
            return self.store.update(identity,self._validated(data,self.store.get(identity)),revision)

    def delete_profile(self,identity,revision):
        with self.lock:
            if identity in self.sessions and self.sessions[identity].state=='connected':
                raise SerialError('busy','Disconnect before deleting the profile')
            self.store.delete(identity,revision)
            if identity in self.sessions:
                self.sessions.pop(identity).close()

    def connect(self,identity, *, _restoring=False):
        with self.lock:
            if self.restore_stop.is_set():
                raise SerialError('disconnected', 'Serial service is shut down')
            p = self.store.get(identity)
            if not _restoring and self._restorable(p):
                self.store.connection_intent(identity, {'enabled': True, 'revision': p['revision'],
                                                       'device_id': p['settings']['device_id']})
                self.restore_state.setdefault(identity, {'attempts': 0}).update(next_attempt=0, failures=0)
            if identity in self.sessions:
                if self.sessions[identity].state=='connected':
                    return self.status(identity)
                self.sessions.pop(identity).close()
            d = self.catalog.get(p['module_id']).descriptor
            settings = p['settings']
            if not settings.get('port'):
                raise SerialError('port_unavailable','Select a port and press Set first')
            choices = self.port_provider()
            if settings.get('device_id'):
                choices = [x for x in choices if x.get('device_id')==settings['device_id']]
            else:
                choices = [x for x in choices if x['port']==settings['port']]
            if len(choices)!=1 or not choices[0].get('available',True):
                raise SerialError('port_unavailable','Saved device is unavailable or ambiguous')
            active = deepcopy(p)
            active['settings']['port'] = choices[0]['port']
            for s in self.sessions.values():
                if s.state=='connected' and self._same_port(choices[0],s.profile['settings']):
                    raise SerialError('port_busy','Port already belongs to another profile')
            parser = self.catalog.protocol(p['module_id'],settings.get('variant'))
            transport = self.transport_factory(active['settings'])
            try:
                self.sessions[identity] = Session(active,d,transport,parser,self.log_root)
                if self._restorable(p):
                    self.restore_state.setdefault(identity, {'attempts': 0}).update(
                        connected_at=time.monotonic(), state='connected', last_error=None,
                        last_errno=None, last_errno_name=None, last_error_at=None)
            except Exception:
                transport.close()
                raise
            return self.status(identity)

    def disconnect(self,identity):
        with self.lock:
            self.store.get(identity)
            self.store.connection_intent(identity, {'enabled': False})
            self.restore_state.pop(identity, None)
            if identity in self.sessions:
                self.sessions[identity].close()
            return self.status(identity)

    def _session(self,identity):
        with self.lock:
            self.store.get(identity)
            if identity not in self.sessions:
                raise SerialError('disconnected','Connect first')
            return self.sessions[identity]

    def status(self,identity):
        with self.lock:
            p = self.store.get(identity)
            if identity in self.sessions:
                result = self.sessions[identity].snapshot()
                result['needs_reconnect'] = result['active_revision'] != p['revision']
            else:
                result = {'state':'disconnected','receive_state':'no_data','needs_reconnect':False,
                          'recording':None,'polling':False,'rx_bytes':0,'tx_bytes':0,'parse_errors':0}
            restore = deepcopy(self.restore_state.get(identity, {}))
            restore.update(enabled=bool((p.get('auto_restore') or {}).get('enabled')),
                           device_id=p['settings'].get('device_id'))
            restore.setdefault('state', 'pending' if restore['enabled'] else 'disabled')
            restore.pop('connected_at', None)
            restore.pop('next_attempt', None)
            return {'schema':'ax4lab.serial_status.v1','profile_id':identity,'saved_revision':p['revision'],
                    **result, 'auto_restore': restore}

    def latest(self,identity):
        status = self.status(identity)
        with self.lock:
            s = self.sessions.get(identity)
        with s.cv if s else threading.RLock():
            value = deepcopy(s.measurement) if s else None
        return {'measurement':value,'age_s':status.get('age_s'),
                'stale':status['receive_state']=='stale','state':status['state']}

    def events(self,identity,after=0):
        self.store.get(identity)
        with self.lock:
            s = self.sessions.get(identity)
        return s.events(after) if s else {'session_id':None,'cursor':0,'gap':False,'events':[]}

    def zero_for_transfer(self, binding):
        """Use the bound physical CAS session exclusively for the empty-pan check."""
        with self.lock:
            profile = self.store.get(binding['profile_id'])
            session = self._session(profile['id'])
            if (self.transport_factory is not open_transport or profile['module_id'] != 'cas_mwii_plus'
                    or session.id != binding['session_id'] or session.profile['revision'] != profile['revision']
                    or binding['revision'] != profile['revision'] or session.state != 'connected'):
                raise ValueError("Physical scale session required")
        return session.zero_for_transfer()

    def transfer_frames(self, binding, sequences):
        """Authenticate a contiguous transfer window against the actual serial owner."""
        with self.lock:
            profile = self.store.get(binding['profile_id'])
            session = self._session(profile['id'])
            with session.cv:
                if (self.transport_factory is not open_transport or profile['module_id'] != 'cas_mwii_plus'
                        or session.state != 'connected' or session.id != binding['session_id']
                        or session.profile['revision'] != profile['revision'] or profile['revision'] != binding['revision']
                        or len(sequences) != 3):
                    raise ValueError("Physical scale session required")
                rows = [r for r in session.history if r['kind'] == 'measurement'
                        and sequences[0] <= r['sequence'] <= sequences[-1]]
                if [r['sequence'] for r in rows] != sequences:
                    raise ValueError("CAS frames missing or not contiguous")
                return deepcopy(rows)

    def mass_window(self, selection):
        """Snapshot selected received frames without issuing a scale request."""
        from .mass import received_mass
        with self.lock:
            profile = self.store.get(selection['profile_id'])
            session = self._session(profile['id'])
            with session.cv:
                return received_mass(profile, session, selection,
                                     synthetic=self.transport_factory is not open_transport)

    def read(self,identity,timeout_s=None):
        s = self._session(identity)
        value = timeout_s if timeout_s is not None else s.profile['settings']['timeout_s']
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not .1<=value<=30:
            raise SerialError('invalid_config','Timeout must be 0.1–30 seconds')
        return s.read(value)

    def polling(self,identity,enabled,interval_s=1):
        if not isinstance(enabled,bool) or not isinstance(interval_s,(int,float)) or not math.isfinite(interval_s) or not .2<=interval_s<=3600:
            raise SerialError('invalid_config','Interval must be 0.2–3600 seconds')
        with self.lock:
            self._session(identity).polling(enabled,interval_s)
        return self.status(identity)

    def record(self,identity,enabled):
        with self.lock:
            return self._session(identity).record(enabled)

    def recordings(self):
        rows = []
        for p in sorted(self.log_root.glob('*/manifest.json'),reverse=True):
            if re.fullmatch('[a-f0-9]{32}',p.parent.name) and p.resolve().is_relative_to(self.log_root.resolve()):
                try:
                    rows.append(json.loads(p.read_text()))
                except (OSError,ValueError):
                    continue
        return sorted(rows,key=lambda r:r.get('started_at',0),reverse=True)

    def recording_file(self,identity,name):
        if not re.fullmatch('[a-f0-9]{32}',identity) or name not in Recording.FILES:
            raise SerialError('not_found','Recording file not found')
        path = (self.log_root/identity/name).resolve()
        if not path.is_relative_to(self.log_root.resolve()) or not path.is_file():
            raise SerialError('not_found','Recording file not found')
        return path

    def shutdown(self):
        self.restore_stop.set()
        if self.restore_thread:
            self.restore_thread.join(timeout=3)
        with self.lock:
            for s in self.sessions.values():
                s.close()
            self.sessions.clear()
