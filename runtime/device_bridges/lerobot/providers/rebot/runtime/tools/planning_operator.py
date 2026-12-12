"""Host-side rearm for the physical planning session."""

import hashlib
import os
from pathlib import Path
import subprocess
import time

import planning


def unit_name():
    ident = hashlib.sha256(os.fsencode(planning.ROOT)).hexdigest()[:12]
    return f'rebot-planning-operator-{ident}'


def stop():
    unit = unit_name()
    if subprocess.run(['systemctl', '--user', 'is-active', '--quiet', unit], timeout=5).returncode != 0:
        return
    subprocess.run(['systemctl', '--user', 'stop', unit], check=True, timeout=15)
    if subprocess.run(['systemctl', '--user', 'is-active', '--quiet', unit], timeout=5).returncode == 0:
        raise RuntimeError('Planning operator did not stop')


def start():
    unit = unit_name()
    started = subprocess.run(['systemctl', '--user', 'is-active', '--quiet', unit], timeout=5).returncode != 0
    if started:
        subprocess.run([
            'systemd-run', '--user', '--quiet', '--collect', f'--unit={unit}',
            '--property=Type=exec', '--property=Restart=on-failure',
            *planning.ros_command(['/usr/bin/python3', Path(__file__).resolve()]),
        ], check=True, timeout=5)
    try:
        planning.run(planning.ros_command(['/usr/bin/python3', planning.ROOT/'tools/planning_ros.py',
                                          'operator-ready']), timeout=15)
    except BaseException:
        if started:stop()
        raise
    return started


def serve():
    import rclpy
    from rclpy.executors import ExternalShutdownException
    from std_srvs.srv import Trigger

    rclpy.init()
    node = rclpy.create_node('planning_operator_rearm')

    def resume(_request, response):
        requested_at = time.time()
        try:
            with planning.lifecycle_lock():
                manager = planning.Manager()
                manager.separate_owner_scope = True
                # The owner ACKs the enable service before publishing its next state.
                planning.wait_for(lambda: manager.state().get('timestamp', 0) >= requested_at, 1)
                response.message = manager.resume()
        except (ValueError, KeyError, RuntimeError, OSError, subprocess.SubprocessError) as error:
            response.message = str(error)
            node.get_logger().warning(f'Planning rearm incomplete: {error}')
        else:
            response.success = True
        return response

    node.create_service(Trigger, '/planning/operator_rearm', resume)
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    serve()
