"""Bounded local output to a ROS publisher in a different Python process."""
import os
import socket
import subprocess
import sys
import time

CHANNELS={'states':b'q','commands':b'a','status':b's','contact':b'c','torque':b't'}
MAX_PACKET=65536


class ProcessTelemetry:
    def __init__(self,script):
        self.socket,child=socket.socketpair(socket.AF_UNIX,socket.SOCK_DGRAM)
        # Linux datagram maximum also depends on SO_SNDBUF. Allow a complete
        # diagnostic status packet while keeping kernel queue memory bounded.
        self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_SNDBUF,MAX_PACKET)
        self.socket.setblocking(False);self.closed=False;self.dropped=0;self.sent=0
        try:
            self.process=subprocess.Popen([sys.executable,'-u',str(script),'--fd',str(child.fileno()),
                '--parent',str(os.getpid())],pass_fds=(child.fileno(),),stdin=subprocess.DEVNULL,
                start_new_session=True)
        except BaseException:self.socket.close();raise
        finally:child.close()
        self.pid=self.process.pid

    def wait_ready(self,timeout=8.):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            if self.process.poll() is not None:raise RuntimeError('Telemetry process exited during startup')
            try:
                if self.socket.recv(32)==b'ready':return
            except BlockingIOError:pass
            time.sleep(.01)
        raise RuntimeError('Telemetry process did not become ready')

    def send(self,key,payload):
        if self.closed:return False
        data=CHANNELS[key]+payload
        if len(data)>MAX_PACKET:raise ValueError('Telemetry packet too large')
        try:self.socket.send(data)
        except OSError:self.dropped+=1;return False
        self.sent+=1;return True

    def publisher(self,key):
        worker=self
        class Publisher:
            def publish(self,message):
                from rclpy.serialization import serialize_message
                return worker.send(key,serialize_message(message))
        return Publisher()

    def snapshot(self):
        return dict(pid=self.pid,running=self.process.poll() is None,sent=self.sent,dropped=self.dropped)

    def close(self,timeout=1.):
        if self.closed:return
        self.closed=True;self.socket.close()
        if self.process.poll() is None:
            self.process.terminate()
            try:self.process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                # This child owns DDS only. It has no CAN handles or motor API.
                self.process.kill();self.process.wait(timeout=2.)
