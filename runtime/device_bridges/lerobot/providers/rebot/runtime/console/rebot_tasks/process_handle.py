"""PID-bound shutdown for Linux hosts including Python builds without pidfd wrappers."""
import ctypes
import os
import signal


def _linux(name, *args):
    libc = ctypes.CDLL(None, use_errno=True)
    function = getattr(libc, name, None)
    if function is None:
        raise RuntimeError(f'{name} unavailable. Use the system Python to stop this service.')
    result = function(*args)
    if result < 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    return result


def terminate_owned(pid, still_owned):
    """Verify the start identity again after pinning the process. Never signal a raw PID."""
    try:
        handle = os.pidfd_open(pid) if hasattr(os, 'pidfd_open') else _linux('pidfd_open', pid, 0)
        try:
            if still_owned():
                if hasattr(signal, 'pidfd_send_signal'):
                    signal.pidfd_send_signal(handle, signal.SIGTERM)
                else:
                    _linux('pidfd_send_signal', handle, signal.SIGTERM, None, 0)
        finally:
            os.close(handle)
    except ProcessLookupError:
        return
