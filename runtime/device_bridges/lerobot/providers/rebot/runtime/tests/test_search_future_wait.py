"""ROS response completion wakes the worker without a polling interval."""
from types import SimpleNamespace as NS
import threading

import pytest
from rclpy.task import Future
import grasp_search


def test_response_wakes_wait_without_unconditional_sleep(monkeypatch):
    monkeypatch.setattr(grasp_search.rclpy, 'ok', lambda: True)
    def reject_sleep(_):
        pytest.fail('A completed ROS response must wake the waiter, not wait for the next poll')
    monkeypatch.setattr(grasp_search.time, 'sleep', reject_sleep)
    future = Future()
    timer = threading.Timer(.002, future.set_result, args=('response',))
    timer.start()
    try:
        assert grasp_search.Search.await_future(NS(stop_event=threading.Event()), future, 1) == 'response'
    finally:
        timer.join()


def test_already_finished_response_and_exception(monkeypatch):
    monkeypatch.setattr(grasp_search.rclpy, 'ok', lambda: True)
    node = NS(stop_event=threading.Event())
    future = Future(); future.set_result('ready')
    assert grasp_search.Search.await_future(node, future, 1) == 'ready'
    future = Future(); future.set_exception(ValueError('service failed'))
    with pytest.raises(ValueError, match='service failed'):
        grasp_search.Search.await_future(node, future, 1)


def test_timeout_cancel_and_shutdown_still_interrupt_wait(monkeypatch):
    monkeypatch.setattr(grasp_search.rclpy, 'ok', lambda: True)
    node = NS(stop_event=threading.Event())
    with pytest.raises(RuntimeError, match='ROS request timed out'):
        grasp_search.Search.await_future(node, Future(), .002)
    node.stop_event.set()
    with pytest.raises(RuntimeError, match='Canceled'):
        grasp_search.Search.await_future(node, Future(), 1)
    future = Future(); future.cancel()
    with pytest.raises(RuntimeError, match='Canceled'):
        grasp_search.Search.await_future(node, future, 1, ignore_stop=True)
    monkeypatch.setattr(grasp_search.rclpy, 'ok', lambda: False)
    with pytest.raises(RuntimeError, match='ROS stopped'):
        grasp_search.Search.await_future(node, Future(), 1, ignore_stop=True)


def test_recovery_wait_can_ignore_stop(monkeypatch):
    monkeypatch.setattr(grasp_search.rclpy, 'ok', lambda: True)
    node = NS(stop_event=threading.Event()); node.stop_event.set()
    future = Future()
    timer = threading.Timer(.002, future.set_result, args=('recovered',))
    timer.start()
    try:
        assert grasp_search.Search.await_future(node, future, 1, ignore_stop=True) == 'recovered'
    finally:
        timer.join()
