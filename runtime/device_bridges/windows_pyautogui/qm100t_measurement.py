"""Optional receive-only serial acceleration with immediate Windows fallback."""
from copy import deepcopy
import math
import time


SERIAL_PROFILE = 'df05107c3183488cb9874debd7bd4802'


class QMMeasurementReader:
    def __init__(self, windows_reader, serial_owner):
        self.windows_reader, self.serial_owner = windows_reader, serial_owner
        self.verified_serial = None
        self.window_session = None

    def _serial(self):
        """Never wait for the lock held while a receiver is being reopened."""
        owner, lock = None, None
        try:
            owner = self.serial_owner()
            if owner is None:
                return None
            lock = owner.lock
            if not lock.acquire(blocking=False):
                lock = None
                return None
            status = owner.status(SERIAL_PROFILE)
            settings = status.get('active_settings') or {}
            if (status.get('state') != 'connected' or status.get('needs_reconnect') is not False
                    or status.get('active_revision') != status.get('saved_revision')
                    or not status.get('session_id') or not str(settings.get('device_id', '')).startswith('usb:')):
                return None
            latest = owner.latest(SERIAL_PROFILE)
            m = latest.get('measurement') or {}
            stamp = m.get('received_at')
            if (latest.get('state') != 'connected' or latest.get('stale') is not False
                    or m.get('valid') is not True or m.get('checksum_valid') is not True
                    or m.get('variant') != 'observed60' or type(stamp) not in (int, float)
                    or not 0 <= time.time()-stamp <= .5):
                return None
            for key, unit in [('load', 'kgf'), ('disp1', 'mm'), ('disp2', 'mm'), ('load_range', 'kgf')]:
                value = (m.get('values') or {}).get(key)
                if ((m.get('units') or {}).get(key) != unit or type(value) not in (int, float)
                        or not math.isfinite(value)):
                    return None
            key = (status['session_id'], settings['device_id'], status['active_revision'])
            return key, deepcopy(m)
        except Exception:
            return None
        finally:
            if lock is not None:
                lock.release()

    @staticmethod
    def _agrees(serial, windows):
        try:
            if (windows.get('source') != 'windows_native' or windows.get('valid') is not True
                    or not windows.get('session_id') or not 0 <= time.time()-windows['received_at'] <= 2.):
                return False
            for name in ('disp1', 'disp2'):
                if windows['units'][name] != 'mm' or abs(serial['values'][name]-windows['values'][name]) > .5:
                    return False
            load = windows['values']['load']
            return (windows['units']['load'] == 'kgf'
                    and abs(serial['values']['load']-load) <= max(.1, abs(load)*.05))
        except (KeyError, TypeError, ValueError):
            return False

    def __call__(self):
        auxiliary = self._serial()
        if auxiliary is not None and auxiliary[0] == self.verified_serial:
            return self._serial_result(*auxiliary)
        # Reacquire the native reference even if a stale USB stream returns
        # under the same session ID. A previous comparison is no longer current.
        self.verified_serial = None
        result = self.windows_reader()
        if (auxiliary is not None and result.get('ok') is True
                and self._agrees(auxiliary[1], result.get('measurement') or {})):
            self.verified_serial = auxiliary[0]
            self.window_session = result['measurement']['session_id']
            return self._serial_result(*auxiliary)
        return result

    def _serial_result(self, key, measurement):
        # A reconnected auxiliary session must not masquerade as a changed QM
        # application. Pin the same native window identity across source changes.
        measurement.update(source='serial_auxiliary', session_id=self.window_session,
                           serial_session_id=key[0], serial_device_id=key[1])
        return {'ok': True, 'status': 'ready', 'measurement': measurement}
