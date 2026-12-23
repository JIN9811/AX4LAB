"""Local gravity transport; no ROS graph, CAN connection or motor operations."""
import json
import math
import socket
import time
import uuid
import pytest


def address():
    return 'gravity-test-'+uuid.uuid4().hex


def test_fresh_reply_uses_original_acquisition_time_and_same_torques():
    from rebot_vr_mock.gravity_ipc import GravityClient, GravityServer
    name=address();expected=[0.,1.,2.,3.,0.,0.]*2
    with GravityServer(name,lambda values:expected) as server, GravityClient(name) as client:
        sampled=time.monotonic()-.02
        assert client.submit({'left_joint1':.1},sampled)
        assert server.step(.1)
        values,stamp=client.poll()
        assert values==expected and stamp==sampled


def test_stopped_gravity_never_relabels_old_reply_as_new():
    from rebot_vr_mock.gravity_ipc import GravityClient, GravityServer
    name=address()
    with GravityServer(name,lambda values:[0.]*12) as server, GravityClient(name) as client:
        client.submit({},time.monotonic()-.2)
        server.step(.1)
        assert client.poll() is None


def test_gravity_queue_is_bounded_and_unavailable_server_never_blocks():
    from rebot_vr_mock.gravity_ipc import GravityClient, GravityServer
    name=address()
    with GravityClient(name) as client:
        assert not client.submit({},time.monotonic())
        with GravityServer(name,lambda values:[0.]*12):
            start=time.monotonic()
            for i in range(200):client.submit({},time.monotonic())
            assert time.monotonic()-start<.1
            assert len(client.pending)<=16
            assert client.dropped>0


def test_wrong_session_and_replayed_reply_cannot_update_gravity():
    from rebot_vr_mock.gravity_ipc import GravityClient
    name=address();server=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM)
    server.bind('\0'+name)
    try:
        with GravityClient(name) as client:
            client.submit({},time.monotonic());payload,peer=server.recvfrom(65536);request=json.loads(payload)
            response={k:request[k] for k in ('session','sequence')};response['torques']=[0.]*12
            wrong=dict(response,session='old-session');server.sendto(json.dumps(wrong).encode(),peer)
            assert client.poll() is None
            server.sendto(json.dumps(response).encode(),peer);assert client.poll() is not None
            server.sendto(json.dumps(response).encode(),peer);assert client.poll() is None
    finally:server.close()


@pytest.mark.parametrize('bad',[[0.]*11,[0.]*11+[math.nan],[99.]*12])
def test_invalid_gravity_is_not_accepted(bad):
    from rebot_vr_mock.gravity_ipc import GravityClient, GravityServer
    name=address()
    with GravityServer(name,lambda values:bad) as server, GravityClient(name) as client:
        client.submit({},time.monotonic());server.step(.1)
        assert client.poll() is None

