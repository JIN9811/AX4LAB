"""Credentials: AX4LAB web interface."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from dotenv import dotenv_values
from typing import Any


def _read_workspace_settings(path: Path) -> dict[str, Any]:
    """Read a workspace settings JSON file, returning an empty dict on first use/corruption."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _write_workspace_settings(path: Path, payload: dict[str, Any]) -> dict[str, Any]:
    """Persist workspace settings under memory/ using an atomic-ish replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return payload


def _mask_api_key(value: str) -> str:
    """Return a display-safe API key hint without exposing the secret."""
    clean = str(value or "").strip()
    if not clean:
        return ""
    if len(clean) <= 8:
        return "*" * len(clean)
    return f"{clean[:4]}••••{clean[-4:]}"


def bind_credentials(services):
    def _read_openai_api_key_from_local_env() -> tuple[str, str]:
        """Read only OPENAI_API_KEY from supported local env sources."""
        env_key = str(os.getenv("OPENAI_API_KEY", "")).strip()
        if env_key:
            return env_key, "env"
        for env_path in (services.resolve_path(".env"), services.resolve_path("env")):
            if not env_path.exists() or not env_path.is_file():
                continue
            try:
                file_key = str(dotenv_values(env_path).get("OPENAI_API_KEY") or "").strip()
            except Exception:
                file_key = ""
            if file_key:
                return file_key, env_path.name
        return "", "none"

    def _read_api_key_settings(*, import_env: bool = True) -> dict[str, Any]:
        """Read the gitignored API key settings file, initializing from .env on first use."""
        path = services.API_KEY_SETTINGS_PATH
        existed = path.exists()
        settings = _read_workspace_settings(path) if existed else {}
        env_key, env_source = services._read_openai_api_key_from_local_env()
        api_key = str(settings.get("api_key") or "").strip()
        source = str(settings.get("source") or "").strip()
        if import_env and not existed and env_key:
            settings = {
                "schema": "api_key.v1",
                "provider": "openai",
                "api_key": env_key,
                "base_url": services.API_KEY_DEFAULT_BASE_URL,
                "enabled": True,
                "source": env_source,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            _write_workspace_settings(path, settings)
            return settings
        enabled = bool(settings.get("enabled", False))
        return {
            "schema": "api_key.v1",
            "provider": "openai",
            "api_key": api_key,
            "base_url": str(settings.get("base_url") or services.API_KEY_DEFAULT_BASE_URL),
            "enabled": enabled,
            "source": source or ("memory" if api_key else "none"),
            "updated_at": str(settings.get("updated_at") or ""),
        }

    def _write_api_key_settings(api_key: str, *, enabled: bool, source: str = "user", base_url: str | None = None) -> dict[str, Any]:
        """Persist OpenAI API key settings to the local gitignored single-file store."""
        clean_key = str(api_key or "").strip()
        payload = {
            "schema": "api_key.v1",
            "provider": "openai",
            "api_key": clean_key,
            "base_url": base_url or services.controller._deps.agent_context.primary_backends['openai']._base_url,
            "enabled": bool(enabled),
            "source": source,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        return _write_workspace_settings(services.API_KEY_SETTINGS_PATH, payload)

    def _selected_api_endpoint_has_key() -> bool:
        from backends.endpoint_routes import has_endpoint_credentials, role_endpoint_references
        ctx = services.controller._deps.agent_context
        router = ctx.model_routers['openai']
        return has_endpoint_credentials(ctx.primary_backends['openai'], role_endpoint_references(router))

    def _api_key_matches_selected_endpoint(base_url: str) -> bool:
        from backends.endpoint_routes import selected_uses_global_credential, role_endpoint_references
        ctx = services.controller._deps.agent_context
        router = ctx.model_routers['openai']
        return selected_uses_global_credential(ctx.primary_backends['openai'], role_endpoint_references(router), base_url)

    def _public_api_key_settings(settings: dict[str, Any]) -> dict[str, object]:
        """Return API key status without the secret value."""
        api_key = str(settings.get("api_key") or "").strip()
        endpoint_matches = _api_key_matches_selected_endpoint(str(settings.get('base_url') or services.API_KEY_DEFAULT_BASE_URL))
        registered_key = _selected_api_endpoint_has_key()
        enabled = bool(settings.get("enabled") and ((api_key and endpoint_matches) or registered_key))
        return {
            "ok": True,
            "provider": "openai",
            "enabled": enabled,
            "has_key": bool(api_key or registered_key),
            "endpoint_matches": endpoint_matches or registered_key,
            "base_url": services.controller._deps.agent_context.primary_backends['openai']._base_url,
            "key_status": "registered" if api_key or registered_key else "not_registered",
            "source": str(settings.get("source") or ("memory" if api_key else "none")),
            "settings_path": str(services.API_KEY_SETTINGS_PATH),
            "updated_at": str(settings.get("updated_at") or ""),
        }

    async def _apply_runtime_api_key_settings(settings: dict[str, Any], *, emit_event: bool = True) -> dict[str, object]:
        public = _public_api_key_settings(settings)
        bound_url = str(settings.get('base_url') or services.API_KEY_DEFAULT_BASE_URL).rstrip('/')
        key_matches = _api_key_matches_selected_endpoint(bound_url)
        apply_result = await services.controller.apply_openai_api_key(
            str(settings.get("api_key") or "") if key_matches else '',
            enabled=bool(public['enabled']),
            emit_event=emit_event,
            base_url=bound_url,
        )
        public["apply_result"] = apply_result
        public["primary_backend"] = str(apply_result.get("primary_backend") or "")
        public["fallback_backend"] = str(apply_result.get("fallback_backend") or "")
        return public

    def _read_wandb_local_api_key_settings() -> dict[str, Any]:
        """Read the gitignored W&B local API key store."""
        settings = _read_workspace_settings(services.WANDB_LOCAL_API_KEY_SETTINGS_PATH)
        api_key = str(settings.get("api_key") or "").strip()
        return {
            "schema": "wandb_local_api_key.v1",
            "provider": "wandb_local",
            "api_key": api_key,
            "enabled": bool(settings.get("enabled", False)) and bool(api_key),
            "source": str(settings.get("source") or ("memory" if api_key else "none")),
            "updated_at": str(settings.get("updated_at") or ""),
        }

    def _write_wandb_local_api_key_settings(api_key: str, *, enabled: bool, source: str = "user") -> dict[str, Any]:
        """Persist the W&B local API key to a local gitignored file."""
        clean_key = str(api_key or "").strip()
        payload = {
            "schema": "wandb_local_api_key.v1",
            "provider": "wandb_local",
            "api_key": clean_key,
            "enabled": bool(enabled and clean_key),
            "source": source,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        return _write_workspace_settings(services.WANDB_LOCAL_API_KEY_SETTINGS_PATH, payload)

    def _public_wandb_local_api_key_settings(settings: dict[str, Any]) -> dict[str, object]:
        """Return W&B local API key status without exposing the secret value."""
        api_key = str(settings.get("api_key") or "").strip()
        enabled = bool(settings.get("enabled") and api_key)
        return {
            "ok": True,
            "provider": "wandb_local",
            "enabled": enabled,
            "has_key": bool(api_key),
            "key_status": "registered" if api_key else "not_registered",
            "source": str(settings.get("source") or ("memory" if api_key else "none")),
            "settings_path": str(services.WANDB_LOCAL_API_KEY_SETTINGS_PATH),
            "updated_at": str(settings.get("updated_at") or ""),
        }

    return (
        _read_openai_api_key_from_local_env,
        _read_api_key_settings,
        _write_api_key_settings,
        _selected_api_endpoint_has_key,
        _public_api_key_settings,
        _apply_runtime_api_key_settings,
        _read_wandb_local_api_key_settings,
        _write_wandb_local_api_key_settings,
        _public_wandb_local_api_key_settings,
    )
