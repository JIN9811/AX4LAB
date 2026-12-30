"""Explicit Load/Unload for an existing local vLLM container."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit

import httpx


def configured_containers(names: str) -> dict[str, DockerVLLM]:
    """Only the server configuration may name containers. The GUI selects a target ID."""
    targets = {}
    for name in map(str.strip, names.split(",")):
        if not name:
            continue
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,247}", name):
            raise ValueError("Invalid container name in AX4LAB_VLLM_DOCKER_CONTAINERS.")
        targets[f"docker:{name}"] = DockerVLLM(name)
    return targets


@dataclass(frozen=True)
class DockerVLLM:
    name: str

    @staticmethod
    async def _request(path: str, *, post: bool = False):
        # Never inherit a remote Docker context or forward model credentials.
        async with httpx.AsyncClient(
            transport=httpx.AsyncHTTPTransport(uds="/var/run/docker.sock"),
            base_url="http://docker", timeout=70 if post else 3, trust_env=False,
        ) as client:
            try:
                response = await client.request("POST" if post else "GET", f"/containers/{path}")
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 304 and post:
                    return  # Already in the requested state.
                if exc.response.status_code == 404:
                    raise RuntimeError("The configured vLLM container was not found.") from None
                raise RuntimeError(f"Local Docker returned HTTP {exc.response.status_code}.") from None
            except httpx.HTTPError:
                raise RuntimeError("Cannot reach the local Docker socket.") from None
            if not post:
                if "/logs?" in path:
                    return response.content.decode("utf-8", errors="replace")
                return response.json()

    @staticmethod
    def check_url(endpoint: dict) -> int:
        url = urlsplit(endpoint["base_url"])
        if (url.scheme != "http" or url.hostname not in {"127.0.0.1", "localhost"}
                or not url.port or url.path.rstrip("/") != "/v1"):
            raise ValueError("Use the local Docker endpoint at http://127.0.0.1:<port>/v1.")
        return url.port

    async def inspect(self, endpoint: dict) -> tuple[str, str]:
        info = await self.inspect_info(endpoint)
        return info["Id"], info["State"]["Status"]

    async def inspect_info(self, endpoint: dict) -> dict:
        port = self.check_url(endpoint)
        info = await self._request(f"{self.name}/json")
        host, config = info["HostConfig"], info["Config"]
        if host.get("AutoRemove"):
            raise RuntimeError("This container deletes itself on stop. Load/Unload requires a reusable container.")
        # HostConfig retains the published port even when the server is stopped.
        bindings = host.get("PortBindings") or {}
        if not any(b.get("HostIp") in {"127.0.0.1", "0.0.0.0", ""} and b.get("HostPort") == str(port)
                   for key, rows in bindings.items() if key.endswith("/tcp") for b in rows or []):
            raise RuntimeError("The selected container does not publish this endpoint's port.")
        args = (config.get("Entrypoint") or []) + (config.get("Cmd") or [])
        names = [v.split("=", 1)[1] if "=" in v else args[i + 1] for i, v in enumerate(args)
                 if v.startswith("--served-model-name=") or (v == "--served-model-name" and i + 1 < len(args))]
        if endpoint["model"] not in names:
            raise RuntimeError("The endpoint model does not match the container's served model name.")
        return info

    async def startup_detail(self, info: dict) -> str:
        """Only return recognized stages and numeric diagnostics from this boot."""
        state = info["State"]
        if state.get("OOMKilled"):
            return "The host ran out of memory during startup."
        if not state.get("StartedAt"):
            return ""
        try:
            since = int(datetime.fromisoformat(state["StartedAt"].replace("Z", "+00:00")).timestamp())
            log = await self._request(f'{info["Id"]}/logs?stdout=1&stderr=1&tail=320&since={since}')
        except (RuntimeError, ValueError, OSError):
            return ""
        memory = re.search(r"Free memory on device [\w:]+ \(([\d.]+)/[\d.]+ GiB\).*?"
                           r"desired GPU memory utilization \([\d.]+, ([\d.]+) GiB\)", log)
        if memory:
            return f"Insufficient GPU memory. {memory[1]} GiB available, {memory[2]} GiB required."
        if "CUDA out of memory" in log:
            return "GPU memory exhausted while loading the model."
        if state["Status"] != "running":
            return ""
        for marker, label in (
            ("Engine core initialization failed", "Engine startup failed"),
            ("Application startup complete", "Checking served model"),
            ("GPU KV cache size", "Warming up inference"),
            ("Starting torch.compile", "Compiling inference kernels"),
            ("Model loading took", "Preparing inference cache"),
            ("Loading model from scratch", "Loading model weights"),
        ):
            if marker in log:
                return label
        return "Starting inference server"

    async def set_running(self, endpoint: dict, running: bool) -> None:
        container_id, state = await self.inspect(endpoint)
        if state not in {"created", "running", "exited"}:
            raise RuntimeError(f"Cannot control a vLLM container in state {state}.")
        if (state == "running") == running:
            return
        # Act on the exact container inspected above, even if the name is reused.
        action = "start" if running else "stop?t=45"
        await self._request(f"{container_id}/{action}", post=True)
        current_id, state = await self.inspect(endpoint)
        if current_id != container_id or state != ("running" if running else "exited"):
            raise RuntimeError(f"Could not confirm the vLLM container transition (state {state}).")
