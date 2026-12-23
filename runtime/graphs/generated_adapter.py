"""
File purpose:
- Safely register and execute explicitly approved Module Designer adapters.

Key functions:
- validate_generated_adapter_file
- load_generated_adapter_run

Safety model:
- Generated Python is never executed just because it exists on disk.
- A module must set handler=module.generated_adapter and metadata.generated_adapter_approved=true.
- The adapter file is statically checked before import and before every runtime load.
"""

from __future__ import annotations

import ast
import hashlib
from types import ModuleType
import inspect
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable

if TYPE_CHECKING:
    from agents.base_agent import AgentResult

GENERATED_MODULE_HANDLER_ID = "module.generated_adapter"

# Registration accepts a small Python subset, not a sandbox for untrusted code.
_ALLOWED_MODULES = {"collections", "dataclasses", "datetime", "enum", "json", "math", "statistics", "typing"}
_ALLOWED_EXPORTS = {
    "__future__": {"annotations"},
    "agents.base_agent": {"AgentResult", "AgentContext"},
    "orchestrator.state": {"Mode", "OrchestratorState", "Stage"},
}
_UNSAFE_NAMES = frozenset({
    "open", "input", "eval", "exec", "compile", "breakpoint", "globals", "locals", "vars",
    "getattr", "setattr", "delattr", "dir", "help", "memoryview",
})


def safe_generated_module_id(module_id: str) -> str:
    """Return a safe single path segment for generated module ids."""
    clean = str(module_id or "").strip()
    if not clean:
        raise ValueError("module_id cannot be empty")
    safe = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in clean)
    if safe != clean:
        raise ValueError(f"Unsafe module_id={module_id}")
    return safe


def generated_adapter_path(modules_root: Path, module_id: str) -> Path:
    """Return the canonical handler.py path for one generated module."""
    return Path(modules_root) / safe_generated_module_id(module_id) / "handler.py"


def _import_allowed(node: ast.Import | ast.ImportFrom) -> bool:
    if isinstance(node, ast.Import):
        return all(alias.name in _ALLOWED_MODULES for alias in node.names)
    if node.level or not node.module:
        return False
    return all(not name.name.startswith("_") and name.name != "*" and
               (node.module in _ALLOWED_MODULES or name.name in _ALLOWED_EXPORTS.get(node.module, ()))
               for name in node.names)


def _constant(value: ast.expr | None) -> bool:
    if value is None:
        return True
    try:
        ast.literal_eval(value)
    except (ValueError, TypeError, RecursionError):
        return False
    return True


def validate_generated_adapter_source(source: str) -> list[str]:
    """Statically validate generated adapter source before import/execution."""
    errors: list[str] = []
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [f"generated adapter syntax error: {exc}"]

    run_defs = [node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == "run"]
    if not run_defs:
        errors.append("generated adapter must define async run(state, ctx)")
    elif len(run_defs) > 1:
        errors.append("generated adapter must define exactly one async run function")
    else:
        args = run_defs[0].args.args
        if len(args) < 2:
            errors.append("generated adapter run must accept state and ctx arguments")

    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if node not in tree.body or not _import_allowed(node):
                errors.append(f"blocked import in generated adapter at line {node.lineno}")
        elif isinstance(node, ast.ClassDef):
            errors.append("generated adapter classes are not supported")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defaults = node.args.defaults + node.args.kw_defaults
            if node.decorator_list or not all(_constant(value) for value in defaults):
                errors.append("adapter functions require literal defaults and no decorators")
        elif isinstance(node, ast.Name) and (node.id in _UNSAFE_NAMES or node.id.startswith("__")):
            errors.append(f"unsupported adapter name at line {node.lineno}")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            errors.append(f"private attribute access at line {node.lineno}")

    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            continue
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if all(isinstance(t, ast.Name) and t.id != "run" for t in targets) and _constant(node.value):
                continue
        errors.append(f"top-level statement is not allowed: {node.__class__.__name__}")
    return errors


def _read_adapter(path: Path) -> tuple[str, str]:
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        raise ValueError("generated adapter file is missing or linked")
    data = path.read_bytes()
    return data.decode("utf-8"), hashlib.sha256(data).hexdigest()


def review_generated_adapter(path: Path) -> tuple[str, list[str]]:
    try:
        source, digest = _read_adapter(path)
    except (OSError, ValueError) as exc:
        return "", [f"cannot read generated adapter: {exc}"]
    return digest, validate_generated_adapter_source(source)


def validate_generated_adapter_file(path: Path) -> list[str]:
    return review_generated_adapter(path)[1]


def generated_adapter_enabled(module_id: str, module_payload: dict[str, Any], modules_root: Path) -> tuple[bool, list[str]]:
    """Return whether a module is explicitly approved for generated adapter execution."""
    module = module_payload.get("module", module_payload) if isinstance(module_payload, dict) else {}
    module = module if isinstance(module, dict) else {}
    metadata = module.get("metadata") if isinstance(module.get("metadata"), dict) else {}
    errors: list[str] = []
    if module.get("handler") != GENERATED_MODULE_HANDLER_ID:
        errors.append(f"module.handler must be {GENERATED_MODULE_HANDLER_ID}")
    if metadata.get("generated_adapter_approved") is not True:
        errors.append("metadata.generated_adapter_approved must be true")
    if metadata.get("pending_handler_registration") is True:
        errors.append("metadata.pending_handler_registration must be false")
    digest, review_errors = review_generated_adapter(generated_adapter_path(modules_root, module_id))
    errors.extend(review_errors)
    if not digest or metadata.get("generated_adapter_sha256") != digest:
        errors.append("Generated source has no matching approval. Review and register it again.")
    return not errors, errors


def load_generated_adapter_run(modules_root: Path, module_id: str, *, expected_hash: str) -> Callable[[Any, Any], Awaitable[AgentResult]]:
    """Validate and compile one immutable snapshot, without consulting pyc files."""
    path = generated_adapter_path(modules_root, module_id)
    source, digest = _read_adapter(path)
    if digest != expected_hash:
        raise RuntimeError("Generated adapter changed after approval")
    errors = validate_generated_adapter_source(source)
    if errors:
        raise RuntimeError("; ".join(errors))
    module = ModuleType(f"atr_generated_{safe_generated_module_id(module_id)}_{digest[:16]}")
    # Postpone annotations, as in this module, to keep imports free of annotation evaluation.
    exec(compile(source, str(path), "exec"), module.__dict__)
    run = getattr(module, "run", None)
    if not inspect.iscoroutinefunction(run):
        raise RuntimeError("generated adapter run must be async")
    return run
