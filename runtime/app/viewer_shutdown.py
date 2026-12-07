"""Let browser viewers disconnect before Uvicorn waits for requests to finish."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
import signal
import threading

from anyio import CancelScope, move_on_after
from starlette.responses import StreamingResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from uvicorn import Server


class ViewerStreamResponse(StreamingResponse):
    """Identify a passive browser subscription after the route has selected it."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope["ax4lab.viewer_stream"] = True
        await super().__call__(scope, receive, send)


class ViewerStreamShutdown:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.viewers: set[CancelScope] = set()
        self.draining = False

    def _drain(self) -> None:
        self.draining = True
        for viewer in tuple(self.viewers):
            viewer.cancel()

    @contextmanager
    def _observe_server_signals(self):
        # Lifespan shutdown itself is too late: Uvicorn drains HTTP first.
        # Keep its installed handlers in charge of shutdown and signal replay.
        loop = asyncio.get_running_loop()
        originals = {}

        def on_signal(number, frame):
            loop.call_soon_threadsafe(self._drain)
            originals[number](number, frame)

        self.draining = False
        try:
            if threading.current_thread() is threading.main_thread():
                for number in (signal.SIGINT, signal.SIGTERM):
                    handler = signal.getsignal(number)
                    if isinstance(getattr(handler, "__self__", None), Server):
                        originals[number] = handler
                        signal.signal(number, on_signal)
            yield
        finally:
            for number, handler in originals.items():
                if signal.getsignal(number) is on_signal:
                    signal.signal(number, handler)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            with self._observe_server_signals():
                await self.app(scope, receive, send)
            return
        if scope["type"] != "http" or scope["method"] != "GET":
            await self.app(scope, receive, send)
            return

        with CancelScope() as viewer:
            async def send_response(message: Message) -> None:
                await send(message)
                if message["type"] == "http.response.start" and scope.get("ax4lab.viewer_stream"):
                    self.viewers.add(viewer)
                    if self.draining:
                        viewer.cancel()
                elif message["type"] == "http.response.body" and not message.get("more_body", False):
                    self.viewers.discard(viewer)

            try:
                await self.app(scope, receive, send_response)
            finally:
                self.viewers.discard(viewer)

        if viewer.cancelled_caught:
            # A client which stopped reading must not hold the final chunk open.
            with move_on_after(0.25):
                await send({"type": "http.response.body", "body": b"", "more_body": False})
