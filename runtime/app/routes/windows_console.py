"""Windows console: AX4LAB web interface."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from utils.equipment_profiles import EquipmentProfileStore, scoped_equipment_profile_id


def _rewrite_windows_bridge_console_html(html: str) -> str:
    """Keep the Windows bridge's absolute API calls inside the AX4LAB proxy namespace."""
    prefix = "/equipment/windows/bridge-ui"
    shim = (
        "<script>"
        "(()=>{localStorage.setItem(\"bridgeToken\",\"atr-proxy-session\");"
        "const f=window.fetch.bind(window);window.fetch=(input,init)=>{"
        "if(typeof input==='string'&&input.startsWith('/'))input='" + prefix + "'+input;"
        "init={...init,headers:{...((init||{}).headers||{}),'X-Equipment-Profile':new URLSearchParams(location.search).get('profile_id')||''}};"
        "return f(input,init);};})();"
        "</script>"
    )
    if "</head>" in html:
        return html.replace("</head>", shim + "</head>", 1)
    return shim + html


def install_windows_console(app: FastAPI, services):
    cached_html: str | None = None

    def _bundled_windows_bridge_console_html() -> str:
        """Load the packaged Windows console locally so the operator UI is always viewable."""

        nonlocal cached_html
        if cached_html is not None:
            return cached_html
        source_path = services.RUNTIME_PATHS.runtime_root / "Pyautogui_server_for_window" / "bridge" / "windows_pyautogui_bridge_server.py"
        module_name = "atr_bundled_windows_pyautogui_console"
        spec = importlib.util.spec_from_file_location(module_name, source_path)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Unable to load bundled Windows console source: {source_path}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
        cached_html = _rewrite_windows_bridge_console_html(str(module.INDEX_HTML))
        return cached_html

    @app.get("/equipment/windows/console", response_class=HTMLResponse)
    async def local_windows_equipment_console() -> HTMLResponse:
        """Render the packaged Windows operator console without requiring the remote bridge to be online."""
        return HTMLResponse(content=_bundled_windows_bridge_console_html(), headers={"Cache-Control": "no-store"})

    @app.api_route(
        "/equipment/windows/bridge-ui/{resource_path:path}",
        methods=["GET", "POST", "DELETE"],
        response_class=Response,
    )
    async def proxy_windows_equipment_bridge_ui(resource_path: str, request: Request) -> Response:
        """Serve the selected Windows bridge GUI through AX4LAB without exposing its token."""
        request_body = await request.body()
        bridge = services._equipment_bridge()
        profile_id = scoped_equipment_profile_id() or EquipmentProfileStore(services.RUNTIME_PATHS.memory_root).selected_id()
        tracked = request.method != "GET"
        if tracked:
            with services._EQUIPMENT_AGENTIC_RUN_GUARD:
                try:
                    services._equipment_profile_registry().get(profile_id)
                except ValueError as exc:
                    raise HTTPException(status_code=404, detail=str(exc)) from exc
                services._EQUIPMENT_CONSOLE_ACTIVE_PROFILES[profile_id] = services._EQUIPMENT_CONSOLE_ACTIVE_PROFILES.get(profile_id, 0) + 1
        def proxy_request():
            try:
                return bridge.proxy_ui_request(
                    method=request.method,
                    resource_path=resource_path,
                    query_string=request.url.query,
                    body=request_body,
                    content_type=request.headers.get("content-type", ""),
                )
            finally:
                if tracked:
                    with services._EQUIPMENT_AGENTIC_RUN_GUARD:
                        remaining = services._EQUIPMENT_CONSOLE_ACTIVE_PROFILES[profile_id] - 1
                        if remaining:
                            services._EQUIPMENT_CONSOLE_ACTIVE_PROFILES[profile_id] = remaining
                        else:
                            services._EQUIPMENT_CONSOLE_ACTIVE_PROFILES.pop(profile_id)
        # Disconnecting the browser does not stop a macro already running on Windows.
        result = await asyncio.shield(asyncio.to_thread(proxy_request))
        content = result.get("content", b"")
        content_type = str(result.get("content_type") or "application/octet-stream")
        if content_type.lower().startswith("text/html") and isinstance(content, bytes):
            content = _rewrite_windows_bridge_console_html(content.decode("utf-8", errors="replace")).encode("utf-8")
        return Response(
            content=content,
            status_code=int(result.get("status_code") or 502),
            media_type=content_type.split(";", 1)[0],
            headers={"Cache-Control": "no-store"},
        )

    return proxy_windows_equipment_bridge_ui
