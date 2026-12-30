"""Address-only inference hosts and compatible, explicitly pinned deployments."""
from __future__ import annotations

import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class InferenceEndpoint(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=80)
    # New registrations are compute hosts. Old pinned deployments remain readable.
    profile_id: str = Field(default="", pattern=r"^[a-zA-Z0-9_.-]{0,120}$")
    endpoint: str = Field(max_length=260)
    deployment: str = Field(default="", pattern=r"^([a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,119})?$")
    semantics: str = Field(default="", pattern=r"^([a-zA-Z0-9_-][a-zA-Z0-9_.:-]{0,159})?$")
    fps: int | None = Field(default=None, ge=1, le=120)
    expected_artifact: str = Field(default="", pattern=r"^(sha256:[0-9a-f]{64})?$")

    @field_validator("endpoint")
    @classmethod
    def tcp_address(cls, value: str) -> str:
        match = re.fullmatch(r"(?:tcp/)?([A-Za-z0-9][A-Za-z0-9.-]*):([0-9]{1,5})", value)
        if not match or not 1 <= int(match[2]) <= 65535:
            raise ValueError("Use tcp/host:port, e.g. tcp/127.0.0.1:17447")
        return f"tcp/{match[1]}:{int(match[2])}"

    @model_validator(mode="after")
    def complete_contract(self):
        if any((self.deployment, self.semantics, self.fps, self.expected_artifact, self.profile_id)):
            if not (self.deployment and self.semantics and self.fps):
                raise ValueError("Incomplete deployment metadata")
        return self

    def client_config(self) -> dict:
        if not self.deployment:
            raise ValueError("Discover the active deployment before connecting")
        args = self.model_dump(include={"endpoint", "deployment", "semantics", "expected_artifact"},
                               exclude_defaults=True)
        return dict(**args, mode="chunk", chunk_merge="aligned", refill_seconds=0.8, encoding="raw")

    def arguments(self) -> list[str]:
        return ["--inference.type=remote", *(f"--inference.{k}={v}" for k, v in self.client_config().items())]


# Keep the original API import and pinned store usable by older clients.
SmolVLAEndpoint = InferenceEndpoint
HOSTS = "lerobot_inference_hosts.json"
PINNED = "lerobot_remote_endpoints.json"


def _read(path: Path) -> dict[str, InferenceEndpoint]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError
        return {key: InferenceEndpoint.model_validate(item) for key, item in data.items()}
    except (OSError, ValueError) as exc:
        raise ValueError("Cannot read LeRobot remote endpoints") from exc


def load_endpoints(root: Path) -> dict[str, InferenceEndpoint]:
    hosts, pinned = _read(root / HOSTS), _read(root / PINNED)
    if hosts.keys() & pinned.keys():
        raise ValueError("Duplicate LeRobot endpoint ID")
    return {**hosts, **pinned}


def save_endpoints(root: Path, entries: dict[str, InferenceEndpoint]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for filename, pinned in ((HOSTS, False), (PINNED, True)):
        path = root / filename
        subset = {k: v for k, v in entries.items() if bool(v.deployment) == pinned}
        if _read(path) == subset:
            continue
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=root, delete=False) as tmp:
            json.dump({k: v.model_dump(exclude_defaults=True) for k, v in subset.items()},
                      tmp, indent=2, ensure_ascii=False)
        Path(tmp.name).replace(path)


def resolve_endpoint(root: Path, key: str, profile_id: str, policy_type: str) -> InferenceEndpoint:
    entry = load_endpoints(root).get(key)
    if not entry:
        raise ValueError("Select a registered inference server")
    if entry.deployment and policy_type.strip().lower() != "smolvla":
        raise ValueError("This pinned deployment requires SmolVLA")
    if entry.profile_id and entry.profile_id != profile_id:
        raise ValueError(f"This deployment requires robot profile {entry.profile_id}")
    return entry
