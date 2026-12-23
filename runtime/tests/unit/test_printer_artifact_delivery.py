"""File transfer is separate from the AX4LAB control server. Use loopback and temporary artifacts."""

import hashlib
import http.client
import socket

import pytest

from device_bridges.printer_fleet import artifact_delivery as delivery


def request(address, url, source="127.0.0.2", method="GET", **headers):
    with_client = http.client.HTTPConnection(*address, timeout=3, source_address=(source, 0))
    try:
        with_client.request(method, url, headers=headers)
        response = with_client.getresponse()
        return response.status, response.read(), dict(response.getheaders())
    finally:
        with_client.close()


def fixture_file(root, token, content=b"the checked plate"):
    path = root / token / "trial.lower-bed.gcode.3mf"
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(content)
    return (
        path,
        hashlib.sha256(content).hexdigest(),
        "/printer-artifacts/bambu/" + token + "/" + path.name,
    )


@pytest.fixture
def bench(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        address = sock.getsockname()
    path, digest, route = fixture_file(tmp_path, "a" * 32)
    server = delivery._register(address, "127.0.0.2", tmp_path, path, digest, route)
    try:
        yield address, path, route, server
    finally:
        delivery.close_deliveries()


def test_only_local_validation_and_bound_printer_can_read_one_immutable_export(bench):
    address, path, route, srv = bench
    expected = path.read_bytes()
    assert request(address, route, "127.0.0.1")[:2] == (200, expected)
    status, body, headers = request(address, route, method="HEAD")
    assert (status, body) == (200, b"") and int(headers["Content-Length"]) == len(expected)
    assert request(address, route, "127.0.0.3")[0] == 404
    for wrong in [
        "/",
        "/api/state",
        route + "?q=1",
        route + ".manifest.json",
        route + "/../secrets",
        route.replace(".gcode.", ".%67code."),
    ]:
        assert request(address, wrong)[0] == 404
    assert request(address, route, method="POST")[0] == 501
    assert request(address, route, Range="bytes=1-5")[:2] == (206, expected[1:6])
    assert request(address, route, Range="bytes=6-")[:2] == (206, expected[6:])
    assert request(address, route, Range="bytes=50-90")[0] == 416
    assert request(address, route, Range="bytes=3-2")[0] == 416
    assert request(address, route)[:2] == (200, expected)
    srv.join(timeout=2)
    assert not srv.is_alive()
    with pytest.raises(OSError):
        request(address, route)


def test_printer_pair_do_not_share_permissions_or_close_each_others_transfers(bench, tmp_path):
    address, _path, route, srv = bench
    second, digest, other = fixture_file(tmp_path, "b" * 32)
    assert srv is delivery._register(address, "127.0.0.3", tmp_path, second, digest, other)
    assert request(address, other)[0] == 404
    assert request(address, route)[0] == 200
    assert request(address, route)[0] == 404
    assert request(address, other, "127.0.0.3")[:2] == (200, second.read_bytes())
    srv.join(timeout=2)
    assert not srv.is_alive()


def test_changed_file_and_symlink_or_unbound_route_cannot_be_fetched(bench, tmp_path):
    address, path, route, _srv = bench
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    path.write_bytes(b"changed")
    assert request(address, route)[0] == 409
    for root, data, key in [
        (tmp_path, path, route),
        (tmp_path, path, route + ".bad"),
        (tmp_path / "other", path, route),
    ]:
        with pytest.raises(ValueError):
            delivery._register(address, "127.0.0.2", root, data, digest, key)
    copy = tmp_path / "original"
    copy.write_bytes(b"the checked plate")
    path.unlink()
    path.symlink_to(copy)
    assert request(address, route)[0] == 409
    with pytest.raises(ValueError):
        delivery._register(address, "127.0.0.2", tmp_path, path, digest, route)


def test_expiry_and_shutdown_close_unclaimed_exports(bench, tmp_path):
    address, path, route, srv = bench
    delivery.close_deliveries()
    assert not srv.is_alive()
    past = delivery._register(
        address,
        "127.0.0.2",
        tmp_path,
        path,
        hashlib.sha256(path.read_bytes()).hexdigest(),
        route,
        ttl=0.07,
    )
    past.join(timeout=2)
    assert not past.is_alive()


@pytest.mark.parametrize(
    "host,peer,safely_bound",
    [
        ("192.168.50.146", "192.168.50.12", True),
        ("10.0.1.6", "10.0.1.8", True),
        ("127.0.0.1", "192.168.50.12", False),
        ("0.0.0.0", "192.168.50.12", False),
        ("192.168.50.5", "192.168.50.5", False),
        ("192.168.50.5", "example.org", False),
        ("192.168.50.5", "8.8.8.8", False),
        ("127.0.0.1", "127.0.0.2", False),
    ],
)
def test_lan_pair_must_be_two_distinct_private_addresses(host, peer, safely_bound):
    assert delivery.lan_pair(host, peer) is safely_bound
