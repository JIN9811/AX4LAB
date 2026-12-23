"""Explicit, in-process bindings to installed settings owners. Never dispatch HTTP."""

from __future__ import annotations

from contextlib import nullcontext
from copy import deepcopy
from dataclasses import dataclass, field, replace
import json
import re
from typing import Callable, ContextManager, Literal, get_args, get_origin

from pydantic import BaseModel

from .fields import _validate_field, _validate_value, _validate_visibility


@dataclass(frozen=True)
class Observation:
    target: str
    revision: str | int
    values: dict  # Complete private owner snapshot, not model or card data.
    requested: tuple[str, ...] = ()  # Explicit fields, supplied only to validation.


@dataclass(frozen=True)
class Preview:
    group: str
    scope: str
    before: Observation
    patch: dict
    values: dict
    changes: dict
    warnings: tuple[str, ...]


class VerificationError(RuntimeError):
    """A write was attempted, but its result could not be verified. Do not retry."""


def _same(left, right):
    # Dict equality treats True as 1; it must not hide a changed safety switch.
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(
        right, sort_keys=True, allow_nan=False
    )


def _leaf(values, spec):
    *parents, name = spec.get("path", spec["key"]).split(".")
    for parent in parents:
        values = values.get(parent) if isinstance(values, dict) else None
    if not isinstance(values, dict) or name not in values:
        raise ValueError("Incomplete owner snapshot")
    return values, name


def _check_snapshot(obs, target):
    if (not isinstance(obs, Observation) or obs.target != target
            or not isinstance(target, str) or not target.strip()
            or type(obs.revision) not in (str, int) or not str(obs.revision).strip()):
        raise ValueError("Unavailable target or revision")
    return deepcopy(obs)


@dataclass(frozen=True)
class SettingGroup:
    """Owner callbacks run synchronously. GUI writes must share the same lock.

    Each field extends workspace metadata with explicit access (review/read_only)
    and an optional trusted dotted path. Exclusions classify other schema leaves.
    The setup owner, not this class, handles next_run confirmation and admission.
    """

    key: str
    topic: str
    label: str
    route: str
    schema: type[BaseModel] | set[str]
    fields: tuple[dict, ...]
    excluded: dict[str, str]
    scopes: tuple[str, ...]
    targets: Callable[[], list[dict]]
    snapshot: Callable[[str], Observation]
    validate: Callable[[Observation, dict], dict | tuple[dict, list[str]]]
    commit: Callable[[Observation, dict], object]
    readback: Callable[[str], Observation]
    lock: ContextManager
    consumer: str = ""
    standalone_reason: str = ""
    nested: dict[str, set[str]] = field(default_factory=dict)
    # Optional owner exclusion shared by save and setup confirmation, never inspection.
    change_guard: Callable[[str], ContextManager] = nullcontext

    def fields_for(self, values: dict) -> tuple[dict, ...]:
        """Installed owners may narrow or resolve a target-specific contract."""
        return self.fields

    @staticmethod
    def _project(values, fields):
        result = {}
        for spec in fields:
            parent, name = _leaf(values, spec)
            _validate_value(spec, parent[name])
            result[spec["key"]] = parent[name]
        return result

    def project(self, values: dict) -> dict:
        """Return only the classified local display values."""
        return self._project(values, self.fields_for(values))

    def observe(self, target: str) -> Observation:
        if sum(item["id"] == target for item in self.targets()) != 1:
            raise ValueError("Unavailable or ambiguous settings target")
        obs = _check_snapshot(self.snapshot(target), target)
        self.project(obs.values)
        return obs

    def preview(self, target: str, patch: dict, scope: str) -> Preview:
        if scope not in self.scopes or not isinstance(patch, dict) or not patch:
            raise ValueError("Unavailable scope or setting")
        before = self.observe(target)
        fields = self.fields_for(before.values)
        editable = {s["key"]: s for s in fields if s["access"] == "review"}
        if patch.keys() - editable.keys():
            raise ValueError("Unavailable scope or setting")
        for key, value in patch.items():
            _validate_value(editable[key], value)
        merged = deepcopy(before.values)
        for key, value in patch.items():
            parent, name = _leaf(merged, editable[key])
            parent[name] = value
        result = self.validate(replace(deepcopy(before), requested=tuple(patch)), merged)
        values, warnings = result if isinstance(result, tuple) else (result, ())
        # Compare the same inputs even when a selector reveals new controls.
        old, new = self._project(before.values, fields), self._project(values, fields)
        changes = {k: v for k, v in new.items() if not _same(v, old[k])}
        expected = deepcopy(before.values)
        for key in changes.keys() & editable.keys():
            parent, name = _leaf(expected, editable[key])
            parent[name] = changes[key]
        if not _same(expected, values):
            raise ValueError("Owner would modify unrelated settings")
        if not changes:
            raise ValueError("No change to review")
        return Preview(self.key, scope, before, dict(patch), expected, changes, tuple(warnings))

    def apply(self, review: Preview) -> Observation:
        """For confirmed workspace defaults only. Caller owns authorization and idle checks."""
        if review.group != self.key or review.scope != "workspace_default":
            raise ValueError("Wrong settings group or scope")
        target = review.before.target
        with self.lock, self.change_guard(target):
            fresh = self.preview(target, review.patch, review.scope)
            if fresh != review or not _same(fresh.values, review.values):
                raise ValueError("Stale settings review")
            self.commit(fresh.before, deepcopy(fresh.values))
            try:
                saved = _check_snapshot(self.readback(target), target)
                if not _same(saved.values, fresh.values):
                    raise ValueError("Mismatched readback")
            except Exception as exc:
                raise VerificationError("Settings write unverified") from exc
            return saved


def _write_routes(router, prefix=""):
    # FastAPI may retain included routers instead of copying their routes.
    for route in router.routes:
        if hasattr(route, "original_router"):
            yield from _write_routes(route.original_router, prefix + route.include_context.prefix)
        for method in (getattr(route, "methods", None) or set()) & {"POST", "PUT", "PATCH"}:
            body = getattr(route, "body_field", None)
            yield f"{method} {prefix}{route.path}", body.field_info.annotation if body else None


def _leaves(model, prefix=""):
    for name, info in model.model_fields.items():
        annotation = info.annotation
        args = get_args(annotation)
        if type(None) in args and len(args) == 2:
            annotation = next(t for t in args if t is not type(None))
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            yield from _leaves(annotation, f"{prefix}{name}.")
        else:
            yield prefix + name, annotation


def _inventory(group, body):
    if isinstance(body, type) and issubclass(body, BaseModel):
        if group.schema is not body:
            raise ValueError("Wrong owner request model")
        leaves = dict(_leaves(body))
    elif isinstance(group.schema, (set, frozenset)):
        # Raw Request endpoints provide the owner's persisted schema explicitly.
        leaves = dict.fromkeys(group.schema)
    else:
        raise ValueError("Missing owner schema")
    for path, children in group.nested.items():
        annotation = leaves.pop(path)
        if not children or (get_origin(annotation) or annotation) is not dict:
            raise ValueError("Invalid nested owner schema")
        leaves.update(dict.fromkeys(f"{path}.{child}" for child in children))
    return leaves


def _check_fields(group, body):
    leaves = _inventory(group, body)
    declared = set(group.excluded)
    if not group.fields or any(not isinstance(r, str) or not r.strip()
                               for r in group.excluded.values()):
        raise ValueError("Missing field or exclusion reason")
    metadata = {}
    for spec in group.fields:
        public = _validate_field({k: v for k, v in spec.items() if k not in {"access", "path"}})
        key, kind = public["key"], public["type"]
        path = spec.get("path", key)
        if key in metadata or path in declared:
            raise ValueError("duplicate field")
        if spec.get("access") not in {"review", "read_only"}:
            raise ValueError("Missing field policy")
        allowed = {"boolean": bool, "integer": int, "number": float, "enum": str}
        annotation = leaves.get(path)
        if get_origin(annotation) is Literal:
            annotation = type(get_args(annotation)[0])
        if kind not in allowed or (annotation is not None and annotation != allowed[kind]):
            raise ValueError("Invalid field type")
        declared.add(path)
        metadata[key] = public
    if declared != leaves.keys():
        raise ValueError(f"Unclassified or unknown fields: {sorted(declared ^ leaves.keys())}")
    for spec in metadata.values():
        _validate_visibility(spec, metadata)


def _check_binding(group, app):
    if (not all(re.fullmatch(r"[a-z0-9][a-z0-9_]*(?:\.[a-z0-9_]+)*", s)
                for s in (group.key, group.topic)) or not group.label.strip()):
        raise ValueError("Invalid settings identity")
    operations = (group.targets, group.snapshot, group.commit, group.readback, group.validate, group.change_guard)
    if not all(map(callable, operations)) or not isinstance(group.lock, ContextManager):
        raise ValueError("Missing owner operation")
    if group.scopes == ("workspace_default", "next_run"):
        if not group.consumer.strip() or group.standalone_reason:
            raise ValueError("Missing experiment consumer")
    elif (group.scopes != ("workspace_default",)
          or not group.standalone_reason.strip() or group.consumer):
        raise ValueError("Invalid scopes or missing standalone reason")
    bodies = [body for route, body in _write_routes(app) if route == group.route]
    if len(bodies) != 1:
        raise ValueError("Missing or ambiguous installed route")
    _check_fields(group, bodies[0])


class SettingsRegistry:
    """Keep invalid contributions out of Chat; report them at the contract-test gate."""

    def __init__(self, app, *, excluded_routes: dict[str, str] | None = None):
        self.app = app
        self.excluded_routes = dict(excluded_routes or {})
        self._groups: dict[str, SettingGroup] = {}
        self._seen: set[str] = set()
        self._errors: list[str] = []

    def register(self, binding: SettingGroup) -> None:
        try:
            if binding.key in self._seen:
                self._groups.pop(binding.key, None)
                raise ValueError("duplicate group")
            self._seen.add(binding.key)
            _check_binding(binding, self.app)
            self._groups[binding.key] = replace(
                binding, fields=deepcopy(binding.fields), excluded=dict(binding.excluded),
            )
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
            self._errors.append(f"{getattr(binding, 'key', '?')}: {exc}")

    def check(self, *, installed_modules=(), no_settings: dict[str, str] | None = None) -> None:
        """Require a binding or exact exclusion for every installed POST, PUT and PATCH."""
        errors = list(self._errors)
        declared = {g.topic for g in self._groups.values()}
        for module in set(installed_modules) - declared:
            reason = (no_settings or {}).get(module)
            if not isinstance(reason, str) or not reason.strip():
                errors.append(f"Unclassified module: {module}")
        covered = {g.route for g in self._groups.values()}
        for route, _ in _write_routes(self.app):
            if route in covered:
                continue
            reason = self.excluded_routes.get(route)
            if not isinstance(reason, str) or not reason.strip():
                errors.append(f"Unclassified settings route: {route}")
        if errors:
            raise ValueError("; ".join(errors))

    def get(self, key: str) -> SettingGroup:
        if key not in self._groups:
            raise ValueError("Unavailable settings group")
        return self._groups[key]

    def experiment_groups(self) -> tuple[SettingGroup, ...]:
        return tuple(g for g in self._groups.values() if "next_run" in g.scopes)

    def describe(self, topic: str) -> list[dict]:
        """Only public declarations, never a profile, saved value, target or route."""
        return [
            {"key": g.key, "topic": g.topic, "label": g.label, "scopes": list(g.scopes),
             "fields": [{k: deepcopy(v) for k, v in spec.items() if k != "path"}
                        for spec in g.fields]}
            for g in self._groups.values() if g.topic == topic
        ]


def settings_registry(app) -> SettingsRegistry:
    if not hasattr(app.state, "settings_registry"):
        app.state.settings_registry = SettingsRegistry(app)
    return app.state.settings_registry
