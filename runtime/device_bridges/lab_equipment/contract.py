"""Device-independent Lab Equipment Bridge v1 boundary."""
from dataclasses import dataclass
from typing import Any, Callable, Protocol

from pydantic import BaseModel, ConfigDict, Field, StrictBool

SCHEMA = 'ax4lab.lab_equipment_bridge.v1'


class BridgeError(ValueError):
    def __init__(self, code, message, status=409):
        super().__init__(message)
        self.code, self.status = code, status


class ParametersRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    parameters: dict[str, Any] = Field(default_factory=dict)


class RunRequest(ParametersRequest):
    confirm_execute: StrictBool = False
    flow_digest: str = Field(min_length=1)


class StopRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    confirm_execute: StrictBool = False


class EquipmentModule(Protocol):
    module_id: str
    profile_ids: tuple[str, ...]
    measurement_tool: str | None

    def describe(self) -> dict: ...
    def validate(self, parameters: dict) -> dict: ...
    def engine_request(self, parameters: dict, digest: str) -> dict: ...


@dataclass(frozen=True)
class EquipmentHost:
    """Existing engine/transport callbacks; construction performs no device I/O."""
    profile: Callable
    flow: Callable
    preflight: Callable
    run: Callable
    stop: Callable
    measurement: Callable
    latest: Callable
