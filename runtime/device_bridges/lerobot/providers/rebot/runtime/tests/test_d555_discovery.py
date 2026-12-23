"""Network recovery of the single, explicitly enabled D555 tracker."""
import sys

import d555_specimen_tracker as tracker


def test_usb_ethernet_reenumeration_rebinds_even_with_the_same_ip():
    discovery = tracker.Discovery(8)
    discovery.frame()
    assert not discovery.failed(None)   # NIC still absent
    assert discovery.failed(17)         # old DDS multicast membership is gone


def test_nic_late_at_startup_and_no_repeated_restarts_without_frames():
    discovery = tracker.Discovery(None)
    assert not discovery.failed(None)
    assert discovery.failed(17)
    offline = tracker.Discovery(17)
    assert not any(offline.failed(17) for _ in range(100))


def test_transient_failure_recovers_in_place_but_stuck_session_reloads_once():
    discovery = tracker.Discovery(17)
    discovery.frame()
    assert not discovery.failed(17)
    discovery.frame()
    assert not discovery.failed(17)
    assert discovery.failed(17)
    reset = tracker.Discovery(17)
    assert not reset.failed(17)
    assert not reset.failed(17)


def test_reexec_keeps_pid_arguments_and_respects_operator_stop(tmp_path, monkeypatch):
    flag = tmp_path / 'tracking.enabled'
    calls = []
    monkeypatch.setattr(tracker.os, 'execv', lambda *args: calls.append(args))
    tracker.refresh_discovery(flag)
    assert not calls
    flag.touch()
    tracker.refresh_discovery(flag)
    assert calls == [(sys.executable, [sys.executable, *sys.argv])]
    assert flag.is_file()


def test_ifindex_is_matched_by_configured_address():
    import socket
    assert tracker.interface_index('127.0.0.1') == socket.if_nametoindex('lo')
    assert tracker.interface_index('192.0.2.199') is None
