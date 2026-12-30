"""Single attempt orchestration, separate from ROS transport and motor control."""


def recover_and_home(backend, attempt, *, home=True):
    reserved = False
    succeeded = False
    try:
        backend.phase('QUIESCING', 'Stopping interrupted work; retaining motor support')
        backend.gate('claim', attempt)
        reserved = True
        backend.stop_tasks()
        backend.wait_idle(attempt)
        backend.check_cancel()
        backend.phase('RECOVERING', 'Checking and recovering the isolated motor once')
        backend.await_heartbeat()
        backend.owner('start')
        backend.wait_recovered(attempt)
        backend.check_cancel()
        if home:
            backend.phase('HOMING', 'Returning Home through the existing collision-checked path')
            backend.await_heartbeat()
            backend.owner_mode(True)
            backend.check_cancel()
            backend.home()
            backend.wait_home(attempt)
            backend.check_cancel()
        succeeded = True
    finally:
        # First close the scoped trajectory permit. No retry/reset/torque OFF.
        backend.phase('FINALIZING', 'Retaining HOLD and closing recovery ownership')
        backend.cleanup(attempt, reserved, succeeded)
    backend.phase('DONE', 'Recovery and Home completed; interrupted task remains stopped' if home
                  else 'Motor support restored in HOLD. Interrupted task remains stopped.')
