"""AX4LAB's local notebook workspace. One on-demand Jupyter child per app."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
import httpx


class Workshop:
    def __init__(self, runtime: Path):
        self.launcher = runtime / "workshops/harness/launch.py"
        self.lock = asyncio.Lock()
        self.child = None
        self.private = None
        self.server = None

    @property
    def running(self):
        return self.child is not None and self.child.returncode is None

    async def _stop(self):
        if self.running:
            try:
                self.child.terminate()
                await asyncio.wait_for(self.child.wait(), timeout=12)
            except asyncio.TimeoutError:
                self.child.kill()
                await self.child.wait()
            except ProcessLookupError:
                pass
        if self.private:
            self.private.cleanup()
        self.private = self.child = self.server = None

    async def close(self):
        async with self.lock:
            await self._stop()

    async def _start(self, origin):
        self.private = TemporaryDirectory(prefix="ax4lab-jupyter-")
        # Keep Jupyter credentials private to this process tree. Never attach to
        # a standalone workshop or to a server already listening on another port.
        env = dict(os.environ, JUPYTER_RUNTIME_DIR=self.private.name,
                   AX4LAB_WORKSHOP_ORIGIN=origin)
        for key in ("JUPYTER_TOKEN", "JUPYTER_TOKEN_FILE", "PYTHONPATH"):
            env.pop(key, None)
        self.child = await asyncio.create_subprocess_exec(
            sys.executable, str(self.launcher), "--managed", "--no-browser", "--port", "0",
            cwd=self.launcher.parent, env=env, stdin=asyncio.subprocess.DEVNULL,
        )
        info = Path(self.private.name) / f"jpserver-{self.child.pid}.json"
        while self.running:
            try:
                server = json.loads(info.read_text(encoding="utf-8"))
            except (FileNotFoundError, json.JSONDecodeError):
                await asyncio.sleep(.1)
                continue
            if server["pid"] != self.child.pid or not server.get("token"):
                raise RuntimeError("Missing authenticated Jupyter session")
            self.server = server
            return
        raise RuntimeError("Jupyter exited during startup")

    async def open(self, origin):
        async with self.lock:
            try:
                if not self.running:
                    await self._stop()
                    await asyncio.wait_for(self._start(origin), timeout=40)
                port = self.server["port"]
                # Let Jupyter issue its normal signed, HTTP-only browser cookie.
                # The server token stays off the page, URL and browser history.
                async with httpx.AsyncClient(trust_env=False) as client:
                    reply = await client.get(
                        f"http://127.0.0.1:{port}/workshop",
                        headers={"Authorization": "token " + self.server["token"]},
                    )
                reply.raise_for_status()
                cookie = next((value for value in reply.headers.get_list("set-cookie")
                               if value.startswith("ax4lab-jupyter-")), None)
                if not cookie:
                    raise RuntimeError("Jupyter session cookie unavailable")
                host = urlsplit(origin).hostname
                return JSONResponse({"url": f"http://{host}:{port}/workshop"},
                                    headers={"Cache-Control": "no-store", "Set-Cookie": cookie})
            finally:
                if not self.server:
                    await self._stop()


def install_tutorials(app: FastAPI, services):
    workshop = Workshop(services.RUNTIME_PATHS.runtime_root)
    app.router.add_event_handler("shutdown", workshop.close)

    @app.get("/tutorials", response_class=HTMLResponse)
    async def tutorials(request: Request):
        return services.templates.TemplateResponse(request=request, name="tutorials.html", context={})

    @app.get("/tutorials/workshop", response_class=HTMLResponse)
    async def tutorial_workspace(request: Request):
        return services.templates.TemplateResponse(
            request=request, name="tutorial_workshop.html", context={},
            headers={"Content-Security-Policy": "frame-ancestors 'none'"},
        )

    @app.get("/api/tutorials/workshop")
    async def workshop_status():
        return {"running": workshop.running and workshop.server is not None}

    @app.post("/api/tutorials/workshop/open")
    async def open_workshop(request: Request):
        # A kernel runs code as the local operator. Remote control-plane access
        # does not grant a Jupyter login.
        origin = request.headers.get("origin")
        if (not request.client or request.client.host not in ("127.0.0.1", "::1")
                or request.url.hostname not in ("127.0.0.1", "localhost")
                or origin != str(request.base_url).rstrip("/")
                or any(k == "forwarded" or k.startswith("x-forwarded-") for k in request.headers)):
            raise HTTPException(403, "Open Tutorials from AX4LAB on this computer.")
        try:
            return await workshop.open(origin)
        except (OSError, RuntimeError, asyncio.TimeoutError, httpx.HTTPError) as exc:
            logging.getLogger(__name__).warning("Workshop launch failed (%s)", type(exc).__name__)
            raise HTTPException(503, "Jupyter could not start. Check the AX4LAB server log and retry.") from exc
