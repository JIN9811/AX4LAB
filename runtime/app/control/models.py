"""Coordinate backend loading, release and pending transitions."""

from __future__ import annotations

import asyncio
import os
from typing import Any
import httpx


class ModelLifecycle:
    async def runtime_model_statuses(self) -> dict[str, Any]:
        """Return managed model statuses for the active vLLM backend."""
        backend = self._deps.agent_context.primary_backends.get("vllm")
        status_fn = getattr(backend, "managed_model_statuses", None)
        if self._deps.agent_context.active_backend != "vllm" or status_fn is None:
            return {
                "ok": False,
                "enabled": False,
                "active_backend": self._deps.agent_context.active_backend,
                "models": [],
                "runtime": self._runtime_profile(),
            }
        try:
            result = await status_fn()
        except Exception as exc:
            return {
                "ok": False,
                "enabled": True,
                "active_backend": "vllm",
                "models": [],
                "runtime": self._runtime_profile(),
                "error": str(exc),
            }
        return {
            "ok": True,
            "enabled": bool(result.get("enabled", False)) if isinstance(result, dict) else False,
            "active_backend": "vllm",
            "models": result.get("models", []) if isinstance(result, dict) else [],
            "runtime": self._runtime_profile(),
        }

    async def load_runtime_model(self, model: str) -> dict[str, Any]:
        """Manually load one managed vLLM model from the GUI."""
        backend = self._deps.agent_context.primary_backends.get("vllm")
        load_fn = getattr(backend, "load_model", None)
        if self._deps.agent_context.active_backend != "vllm" or load_fn is None:
            return {"ok": False, "message": "Managed vLLM runtime is not active."}
        clean_model = str(model or "").strip()
        if not clean_model:
            return {"ok": False, "message": "model is required."}
        self._cancel_pending_vllm_transition()
        try:
            result = await load_fn(clean_model)
        except Exception as exc:
            return {
                "ok": False,
                "message": f"Model load failed: {exc}",
                "status": await self.runtime_model_statuses(),
            }
        await self._emit_control_event("runtime_model_load", f"vLLM model loaded: {clean_model}")
        return {
            "ok": True,
            "message": f"Model loaded: {clean_model}",
            "result": result,
            "status": await self.runtime_model_statuses(),
        }

    async def unload_runtime_model(self, model: str) -> dict[str, Any]:
        """Manually unload one managed vLLM model from the GUI."""
        backend = self._deps.agent_context.primary_backends.get("vllm")
        unload_fn = getattr(backend, "unload_model", None)
        if self._deps.agent_context.active_backend != "vllm" or unload_fn is None:
            return {"ok": False, "message": "Managed vLLM runtime is not active."}
        clean_model = str(model or "").strip()
        if not clean_model:
            return {"ok": False, "message": "model is required."}
        try:
            result = await unload_fn(clean_model)
        except Exception as exc:
            return {
                "ok": False,
                "message": f"Model unload failed: {exc}",
                "status": await self.runtime_model_statuses(),
            }
        await self._emit_control_event("runtime_model_unload", f"vLLM model unloaded: {clean_model}")
        return {
            "ok": True,
            "message": f"Model unloaded: {clean_model}",
            "result": result,
            "status": await self.runtime_model_statuses(),
        }

    async def apply_openai_api_key(self, api_key: str, *, enabled: bool, emit_event: bool = True,
                                 base_url: str | None = None) -> dict[str, Any]:
        """Apply the saved OpenAI API key and update backend fallback priority."""
        clean_key = str(api_key or "").strip()
        from backends.endpoint_routes import has_endpoint_credentials, role_endpoint_references
        api_router = self._deps.agent_context.model_routers.get('openai')
        api_backend = self._deps.agent_context.primary_backends.get('openai')
        endpoint_key = bool(api_router and api_backend and has_endpoint_credentials(api_backend,
            role_endpoint_references(api_router)))
        use_api_key = bool(enabled and (clean_key or endpoint_key))
        effective_key = clean_key if use_api_key else ""
        if use_api_key and clean_key:
            os.environ["OPENAI_API_KEY"] = clean_key
        else:
            os.environ.pop("OPENAI_API_KEY", None)

        touched = 0
        seen: set[int] = set()
        backend_maps = (
            self._deps.agent_context.primary_backends,
            self._deps.agent_context.fallback_backends,
        )
        for registry in backend_maps:
            for backend in registry.values():
                ident = id(backend)
                if ident in seen:
                    continue
                seen.add(ident)
                # Cloud credentials belong only to the OpenAI client. Local or
                # custom vLLM endpoints must retain their own authentication.
                if backend is self._deps.agent_context.primary_backends.get("openai"):
                    setattr(backend, "_api_key", effective_key)
                    setattr(backend, "_api_key_base_url", (base_url or backend._base_url).rstrip('/'))
                    setattr(backend, "_api_routing_enabled", use_api_key)
                    touched += 1

        openai_backend = self._deps.agent_context.primary_backends.get("openai")
        for backend_name, primary_backend in self._deps.agent_context.primary_backends.items():
            if use_api_key and openai_backend is not None:
                self._deps.agent_context.backend_fallbacks[backend_name] = "openai"
                self._deps.agent_context.fallback_backends[backend_name] = openai_backend
            else:
                self._deps.agent_context.backend_fallbacks[backend_name] = backend_name
                self._deps.agent_context.fallback_backends[backend_name] = primary_backend

        active_fallback = self._deps.agent_context.backend_fallbacks.get(
            self._deps.agent_context.active_backend,
            self._deps.agent_context.active_backend,
        )
        if emit_event:
            await self._emit_control_event(
                "runtime_api_key_load" if use_api_key else "runtime_api_key_unload",
                (
                    "API enabled for roles without a serving local model."
                    if use_api_key
                    else "OpenAI API key disabled and local inference restored as first route."
                ),
            )
        return {
            "ok": True,
            "enabled": use_api_key,
            "updated_backends": touched,
            "primary_backend": self._runtime_profile().get("effective_routes", {}).get(
                "orchestrator", {}
            ).get("provider", self._deps.agent_context.active_backend),
            "fallback_backend": active_fallback,
        }

    def _ollama_base_url(self) -> str:
        """Resolve direct Ollama endpoint used for model unload/clear."""
        explicit = os.getenv("OLLAMA_BASE_URL")
        if explicit:
            return explicit.rstrip("/")
        backend_port = os.getenv("NEMOCLAW_BACKEND_PORT", "11434").strip()
        return f"http://127.0.0.1:{backend_port}"

    async def _scale_down_idle_vllm_models(
        self,
        *,
        keep_models: set[str] | None = None,
        include_persistent: bool = False,
    ) -> dict[str, Any]:
        """Scale down NemoClaw-hosted vLLM deployments."""
        backend = self._deps.agent_context.primary_backends.get("vllm")
        scale_down = getattr(backend, "scale_down_idle_models", None)
        if scale_down is None:
            return {"enabled": False, "scaled_down": [], "errors": []}
        if keep_models:
            scale_down_except = getattr(backend, "scale_down_models_except", None)
            if scale_down_except is not None:
                try:
                    result = await scale_down_except(keep_models, include_persistent=include_persistent)
                    return result if isinstance(result, dict) else {"enabled": True, "scaled_down": [], "errors": []}
                except Exception as exc:
                    return {"enabled": True, "scaled_down": [], "errors": [str(exc)]}
        try:
            result = await scale_down(include_persistent=include_persistent)
        except Exception as exc:
            return {"enabled": True, "scaled_down": [], "errors": [str(exc)]}
        return result if isinstance(result, dict) else {"enabled": True, "scaled_down": [], "errors": []}

    def _cancel_pending_vllm_transition(self) -> None:
        """Cancel delayed idle transition when new model work begins."""
        task = self._vllm_transition_task
        if task is not None and not task.done():
            task.cancel()
        self._vllm_transition_task = None

    def _schedule_post_run_vllm_transition(self) -> None:
        """Run vLLM idle transition in the background instead of blocking GUI/API responses."""
        if self._deps.agent_context.active_backend != "vllm":
            return

        self._cancel_pending_vllm_transition()

        async def _runner() -> dict[str, Any]:
            return await self._post_run_vllm_transition()

        task = asyncio.create_task(_runner())
        self._vllm_transition_task = task

        def _clear(done: asyncio.Task[dict[str, Any]]) -> None:
            if self._vllm_transition_task is done:
                self._vllm_transition_task = None
            try:
                done.result()
            except asyncio.CancelledError:
                return
            except Exception:
                return

        task.add_done_callback(_clear)

    async def _post_run_vllm_transition(self) -> dict[str, Any]:
        """After run/planning completion, scale idle vLLM deployments down."""
        if self._deps.agent_context.active_backend != "vllm":
            return {"enabled": False, "action": "none"}

        scale_result = await self._scale_down_idle_vllm_models()
        return {
            "enabled": True,
            "action": "scale_down",
            "scale_down": scale_result,
        }

    async def clear_gpu(self) -> dict[str, Any]:
        """Unload currently resident Ollama models to free GPU memory."""
        if self._run_task and not self._run_task.done():
            await self.stop()

        vllm_clear = await self._scale_down_idle_vllm_models(include_persistent=True)
        base_url = self._ollama_base_url()
        unloaded: list[str] = []
        errors: list[str] = []

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                ps_resp = await client.get(f"{base_url}/api/ps")
                ps_resp.raise_for_status()
                payload = ps_resp.json()
                models = payload.get("models", []) if isinstance(payload, dict) else []
                loaded_model_names: list[str] = []
                for item in models:
                    if isinstance(item, dict):
                        name = str(item.get("name") or item.get("model") or "").strip()
                        if name:
                            loaded_model_names.append(name)

                for model_name in loaded_model_names:
                    try:
                        unload_resp = await client.post(
                            f"{base_url}/api/generate",
                            json={"model": model_name, "prompt": "", "stream": False, "keep_alive": 0},
                        )
                        unload_resp.raise_for_status()
                        unloaded.append(model_name)
                    except Exception as exc:
                        errors.append(f"{model_name}: {exc}")
        except Exception as exc:
            if vllm_clear.get("scaled_down"):
                msg = f"GPU clear completed for vLLM; Ollama clear skipped: {exc}"
                await self._emit_control_event("gpu_clear", msg)
                return {
                    "ok": not vllm_clear.get("errors"),
                    "message": msg,
                    "base_url": base_url,
                    "unloaded_models": unloaded,
                    "vllm": vllm_clear,
                    "errors": [str(exc), *vllm_clear.get("errors", [])],
                }
            msg = f"GPU clear failed: {exc}"
            await self._emit_control_event("gpu_clear", msg)
            return {
                "ok": False,
                "message": msg,
                "base_url": base_url,
                "unloaded_models": [],
                "vllm": vllm_clear,
                "errors": [str(exc), *vllm_clear.get("errors", [])],
            }

        msg = f"GPU clear completed. unloaded={len(unloaded)} vllm_scaled_down={len(vllm_clear.get('scaled_down', []))}"
        await self._emit_control_event("gpu_clear", msg)
        return {
            "ok": len(errors) == 0 and not vllm_clear.get("errors"),
            "message": msg if not errors else f"{msg}, errors={len(errors)}",
            "base_url": base_url,
            "unloaded_models": unloaded,
            "vllm": vllm_clear,
            "errors": errors,
        }
