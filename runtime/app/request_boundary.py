"""Apply the same ingress checks before HTTP dispatch and WebSocket accept."""
import hmac
import ipaddress
import os
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import JSONResponse


def _loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _allowed(scope):
    headers = Headers(scope=scope)
    if len(headers.getlist("host")) != 1 or len(headers.getlist("origin")) > 1:
        return False
    host = headers["host"].lower()
    scheme = {"ws": "http", "wss": "https"}.get(scope["scheme"], scope["scheme"])
    if "origin" in headers and headers["origin"].lower() != f"{scheme}://{host}":
        return False
    if headers.get("sec-fetch-site", "").lower() in {"cross-site", "same-site"}:
        return False
    try:
        target = urlsplit(f"{scheme}://{host}")
        if not target.hostname or target.username is not None or target.path or target.query or target.fragment:
            return False
        _ = target.port
    except ValueError:
        return False

    peer = (scope.get("client") or ("",))[0]
    forwarded = any(h == "forwarded" or h.startswith("x-forwarded-") for h in headers)
    # In-process ASGI transports use a symbolic server name instead of a
    # bound socket. Never accept a symbolic Host alone from a network peer.
    server = (scope.get("server") or ("",))[0]
    if not forwarded and (_loopback(peer) or peer == "testclient"):
        if _loopback(target.hostname) or (server == target.hostname and server.isidentifier()):
            return True
    token = os.getenv("AX4LAB_REMOTE_TOKEN", "")
    if not token or len(headers.getlist("authorization")) != 1:
        return False
    return hmac.compare_digest(headers["authorization"].encode(), f"Bearer {token}".encode())


class RequestBoundary:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in {"http", "websocket"} and not _allowed(scope):
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            await JSONResponse({"detail": "A local same-origin request or authorized remote connection is required."},
                               status_code=403)(scope, receive, send)
            return
        await self.app(scope, receive, send)
