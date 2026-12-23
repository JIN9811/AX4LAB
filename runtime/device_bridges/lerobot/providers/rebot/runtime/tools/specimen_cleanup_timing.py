"""Bounded, best-effort timing for the synchronous task completion boundary."""
from contextlib import contextmanager, nullcontext
import time


class CleanupTiming:
    def __init__(self, node):
        self.node = node
        self.started = time.monotonic()
        self.phase_s = {}
        self.failed_phase = None

    @contextmanager
    def phase(self, name):
        started = time.monotonic()
        try:
            yield
        except BaseException:
            self.failed_phase = self.failed_phase or name
            raise
        finally:
            self.phase_s[name] = self.phase_s.get(name, 0.) + time.monotonic() - started

    def report(self, outcome):
        data = dict(outcome=outcome, total_s=time.monotonic() - self.started,
                    phase_s=self.phase_s, failed_phase=self.failed_phase)
        # Diagnostics must not turn verified cleanup into a failed request.
        try:
            self.node.log('SPECIMEN_CLEANUP_TIMING', **data)
        except Exception:
            pass
        try:
            details = ' '.join(f'{key}={value:.4f}' for key, value in self.phase_s.items())
            self.node.get_logger().info(
                f'Specimen cleanup timing outcome={outcome} total_s={data["total_s"]:.4f} '
                f'failed_phase={self.failed_phase or "none"} {details}')
        except Exception:
            pass


def cleanup_phase(node, name):
    timing = getattr(node, '_specimen_cleanup_timing', None)
    return timing.phase(name) if timing is not None else nullcontext()
