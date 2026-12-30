"""Dispatch explicit resets to the running StarArm loop without opening CAN again."""
import os
import socket
import struct
import time

from .hardware_hold import status_matches


ADDRESS = f"\0ax4lab-stararm-reset-{os.getuid()}"
_CREDENTIALS = struct.Struct("3i")


def request_reset(side, address=ADDRESS):
    """Return None only when there is no live native owner to handle the request."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as client:
        client.settimeout(2)
        client.bind("")
        try:
            client.connect(address)
        except ConnectionRefusedError:
            return None
        client.send(f"{side} {time.monotonic() + 1}".encode())
        try:
            response = client.recv(1024).decode()
        except TimeoutError as exc:
            raise RuntimeError("Native reset acknowledgement missing. No second command sent.") from exc
        if not response.startswith("OK "):
            raise RuntimeError(response)
        return response[3:]


def _snapshot(motor, mid):
    sample = motor.get_state_snapshot()
    if sample is None:
        return None
    cid = sample.state.arbitration_id
    if status_matches(cid, -sample.feedback_age_s, -.1, 0., None, allow_fault=True) != mid:
        return None
    return (cid >> 22) & 3, (cid >> 16) & 63, sample.feedback_sequence


class TeleopReset:
    """On demand, clear only fresh faulted STOPPED drives. No enable, disable or target writes."""

    def __init__(self, address=ADDRESS):
        self.address = address
        self.sock = None
        self.pending = None

    def open(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        sock.setblocking(False)
        sock.bind(self.address)
        self.sock = sock

    def close(self):
        if self.sock is not None:
            self.sock.close()
        self.sock = self.pending = None

    def poll(self, pair):
        if self.sock is None:
            return
        if self.pending is None:
            try:
                msg, ancillary, _, peer = self.sock.recvmsg(64, socket.CMSG_SPACE(_CREDENTIALS.size))
            except BlockingIOError:
                return
            if not peer or not any(
                level == socket.SOL_SOCKET and kind == socket.SCM_CREDENTIALS
                and _CREDENTIALS.unpack(data)[1] == os.getuid()
                for level, kind, data in ancillary
            ):
                return
        else:
            peer, deadline, targets = self.pending
        try:
            if self.pending is None:
                side, expiry = msg.decode().split()
                if side not in ("left", "right", "both") or not time.monotonic() < float(expiry):
                    raise ValueError("Invalid or expired reset request")
                targets = []
                for name in (("left", "right") if side == "both" else (side,)):
                    arm = getattr(pair, name + "_arm")
                    for joint, motor in arm.motors.items():
                        mid = arm._motor_can_ids[joint][0]
                        report = _snapshot(motor, mid)
                        if report and report[0] == 0 and report[1]:
                            targets.append((name, mid, motor, report[2]))
                if not targets:
                    raise RuntimeError("No fresh stopped motor fault on the selected arm. Torque unchanged.")
                for _, _, motor, _ in targets:
                    motor.clear_error()
                self.pending = peer, time.monotonic() + .6, targets
                return
            for _, mid, motor, prior in targets:
                report = _snapshot(motor, mid)
                if not report or report[2] <= prior or report[:2] != (0, 0):
                    if time.monotonic() < deadline:
                        return
                    raise RuntimeError("Reset not confirmed by fresh stopped feedback. No retry sent.")
            labels = ", ".join(f"{side} motor {mid}" for side, mid, _, _ in targets)
            reply = f"OK Cleared {labels}. Cleared motors remain stopped. Other torque unchanged."
        except Exception as exc:
            reply = f"Native reset failed. {exc}"
        self.pending = None
        try:
            self.sock.sendto(reply.encode(), peer)
        except OSError:
            pass  # The requesting CLI exited. Never replay a clear.
