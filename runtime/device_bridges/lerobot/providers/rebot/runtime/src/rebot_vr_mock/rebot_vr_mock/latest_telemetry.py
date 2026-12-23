"""Bounded telemetry delivery; callbacks never run on the motor control thread."""
import threading
import time


class LatestTelemetry:
    def __init__(self, max_pending=8):
        self._condition=threading.Condition()
        self._pending={};self._closed=False;self._limit=max_pending;self._active=None
        self._stats=dict(replaced=0,dropped=0,errors=0,last_error='',delivery_ms=0.)
        self._thread=threading.Thread(target=self._run,name='motor-telemetry',daemon=True)
        self._thread.start()

    def submit(self,key,callback):
        with self._condition:
            if self._closed:return False
            if key in self._pending:self._stats['replaced']+=1
            elif len(self._pending)>=self._limit:
                self._pending.pop(next(iter(self._pending)));self._stats['dropped']+=1
            self._pending[key]=callback
            self._condition.notify()
            return True

    def snapshot(self):
        with self._condition:
            return dict(self._stats,pending=len(self._pending),closed=self._closed,
                active=self._active[0] if self._active else None,
                active_ms=(time.monotonic()-self._active[1])*1000 if self._active else 0.)

    def _run(self):
        while True:
            with self._condition:
                self._condition.wait_for(lambda:self._closed or self._pending)
                if self._closed and not self._pending:return
                key=next(iter(self._pending));callback=self._pending.pop(key)
                self._active=(key,time.monotonic())
            start=time.monotonic()
            try:callback()
            except Exception as exc:
                with self._condition:
                    self._stats['errors']+=1;self._stats['last_error']=str(exc)
            finally:
                with self._condition:
                    self._stats['delivery_ms']=(time.monotonic()-start)*1000
                    self._active=None

    def close(self,timeout=2.,*,drain=False):
        # Discard superseded displays by default. An archive-only worker can
        # finish its queued writes after CAN teardown, with a bounded join.
        with self._condition:
            self._closed=True
            if not drain:self._pending.clear()
            self._condition.notify_all()
        self._thread.join(timeout)
        return not self._thread.is_alive()
