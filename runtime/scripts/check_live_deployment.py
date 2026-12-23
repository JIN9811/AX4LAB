"""Offline Live source-to-deployment check. Never imports an app or reads its state."""
import argparse
import ast
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re

PAGES = {"index", "runtime_ide", "planning", "live_canvas", "printer"}
ROUTES = {
    "app/main.py": set(),
    "app/routes/pages.py": {"/ide/live-canvas", "/api/live-canvas"},
    "app/live_threads.py": {"/api/planning/chat/threads"},
    "app/live_conversation.py": {"/api/planning/chat", "/api/planning/chat/apply"},
    "app/chat_settings.py": {"/api/planning/chat/settings/" + part for part in ("review", "apply", "cancel")},
    "app/device_selection.py": {"/api/experiment/devices/capabilities"},
    "app/experiment_library.py": {"/select", "/{graph_id}/review", "/workcell", "/workcell/recovery", "/workcell/proposal"},
    "app/experimental_planning.py": {"/api/planning/route-design/live-canvas/{digest}"},
}
EXTRA = {"app/live_canvas.py", "app/system_changes.py", "app/chat_evidence.py",
         "app/settings_fabrication.py", "app/settings_lab.py", "workspaces/settings.py",
         "orchestrator/settings_setup.py",
         "agents/core/orchestrator/owner.py",
         "app/equipment_requests.py",
         "app/lerobot_requests.py",
         "app/lerobot_routes.py",
         "app/objective_requests.py",
         "app/planning_display.py",
         "app/printer_requests.py",
         "app/runtime_requests.py",
         "device_bridges/dispatch.py",
         "orchestrator/module_tools.py",
         "agents/analysis/module.py",
         "agents/base_agent.py",
         "agents/bo/module.py",
         "agents/core/guardian/module.py",
         "agents/core/knowledge/module.py",
         "agents/design/module.py",
         "agents/equipment/module.py",
         "agents/harness/owner_lifecycle.py",
         "agents/module_contract.py",
         "agents/module_discovery.py",
         "agents/specimen/module.py",
         "agents/vision/module.py",
         "app/bootstrap.py",
         "device_bridges/module_contract.py",
         "mcp_tools/tool_registry.py",
         "policies/validation_policy.py",
         "scripts/check_live_deployment.py",
         "agents/harness/owner_decision.py", "agents/equipment/agent.py", "agents/equipment/decision.py",
         "agents/equipment/computer_use.py", "agents/analysis/decisions.py", "agents/bo/decision.py",
         "agents/core/orchestrator/decision.py", "agents/core/knowledge/decision.py",
         "agents/core/knowledge/source_curation.py", "agents/design/decision.py", "agents/specimen/decision.py",
         "graphs/modules/equipment/module.yaml", "graphs/modules/orchestrator/module.yaml",
         "app/device_capabilities.py", "app/device_conversation.py", "experiments/device_selection.py",
         "experiments/workcell.py", "experiments/resource_claims.py", "app/planning_recovery.py",
         "app/specimen_pipeline.py", "app/workcell_review.py", "app/resume_routing.py",
         "app/rs_startup.py", "app/workcell_display.py", "agents/manipulation/preparation.py", "policies/guardian_gate.py",
         "agents/manipulation/agent.py", "agents/manipulation/decision.py", "agents/manipulation/module.py",
         "agents/manipulation/frontend/live_report.js", "agents/vision/frontend/live_report.js",
         "graphs/modules/manipulation/module.yaml", "device_bridges/lerobot/tools.py",
         "device_bridges/lerobot/providers/rebot/provider.py", "web/static/lerobot.js",
         "experiments/specimen_queue.py", "experiments/transfer_mass.py", "experiments/removal.py",
         "orchestrator/cycle_progress.py", "agents/vision/agent.py", "agents/vision/pickup.py",
         "agents/vision/decision.py", "agents/vision/structure.py", "agents/manipulation/saved_task.py",
         "utils/specimen_execution.py", "workspaces/design/catalog.py",
         "device_bridges/lerobot/saved_runs.py", "device_bridges/printer_fleet/dispatch.py",
         "device_bridges/lerobot/platen_removal.py",
         "device_bridges/lerobot/manipulation_api.py", "device_bridges/lerobot/task_console.py",
         "device_bridges/windows_pyautogui/bridge.py", "device_bridges/windows_pyautogui/dispatch.py",
         "utils/equipment_runtime_service.py",
         "device_bridges/printer_fleet/bridge.py", "device_bridges/printer_fleet/instances.py",
         "device_bridges/printer_fleet/management.py",
         "device_bridges/lerobot/bridge.py", "agents/design/geometry_adapter.py", "workspaces/catalog.py",
         "orchestrator/langgraph_runtime.py", "orchestrator/step_receipt.py",
         "app/planning_dialogue.py", "app/route_equipment.py",
         "app/controller.py", "app/reviewed_run.py", "app/route_authoring.py", "app/planning_setup.py",
         "knowledge/chat_memory.py", "knowledge/chat_research.py", "backends/chat_cards.py"}


class Links(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.assets, self.links = set(), set()
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key not in ("src", "href") or not value:
                continue
            path = value.partition("?")[0]
            if tag == "a":
                self.links.add(path)
            elif re.fullmatch(r"/static/[\w./-]+", path) and ".." not in path.split("/"):
                self.assets.add("web" + path)


def files(source):
    names = set(ROUTES) | EXTRA | {"distribution-files.json"}
    for folder in ("app/control", "app/routes"):
        names.update(path.relative_to(source).as_posix() for path in (source / folder).glob("*.py"))
    names.update({
        "app/safe_hot_reload.py",
        "app/run_recovery.py",
        "orchestrator/gate_records.py",
        "orchestrator/module_context.py",
        "orchestrator/module_steps.py",
        "orchestrator/runtime_payload.py",
        "orchestrator/stage_admission.py",
        "orchestrator/stage_artifacts.py",
        "orchestrator/stage_bindings.py",
        "orchestrator/stage_events.py",
        "orchestrator/stage_results.py",
        "policies/guardian_filters.py",
        "policies/guardian_response.py",
        "policies/guardian_risk.py",
        "policies/guardian_signals.py",
    })
    names.update(p.relative_to(source).as_posix() for p in (source / "web/static/live_gui_icons").glob("*.svg"))
    for page in PAGES:
        name = f"web/templates/{page}.html"
        names.add(name)
        names.update(Links((source / name).read_text()).assets)
    return sorted(names)


def route_paths(tree):
    # Include literal module prefixes such as _PATH + "/apply", without executing deployed code.
    prefixes = {target.id: node.value.value for node in tree.body
                if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str) for target in node.targets if isinstance(target, ast.Name)}
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for d in fn.decorator_list:
            if not (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)
                    and d.func.attr in ("get", "post") and d.args):
                continue
            arg = d.args[0]
            if isinstance(arg, ast.Constant):
                yield arg.value
            elif (isinstance(arg, ast.BinOp) and isinstance(arg.op, ast.Add) and isinstance(arg.left, ast.Name)
                  and arg.left.id in prefixes and isinstance(arg.right, ast.Constant)
                  and isinstance(arg.right.value, str)):
                yield prefixes[arg.left.id] + arg.right.value


def check(source, target, *, rebot_provider_root=None):
    errors, content = [], {}
    for name in files(source):
        path = target / name
        pinned = (name == "device_bridges/lerobot/providers/rebot/provider.py"
                  and rebot_provider_root is not None
                  and path.resolve() == rebot_provider_root.resolve() / "provider.py")
        if not path.is_file() or not (pinned or path.resolve().is_relative_to(target.resolve())):
            errors.append("missing: " + name)
            continue
        raw = path.read_bytes()
        if hashlib.sha256(raw).digest() != hashlib.sha256((source / name).read_bytes()).digest():
            errors.append("digest: " + name)
        if name.endswith((".html", ".py", ".json")):
            content[name] = raw.decode(errors="replace")
    for page in sorted(PAGES):
        name = f"web/templates/{page}.html"
        links = Links(content.get(name, ""))
        if page in ("index", "runtime_ide") and "/ide/live-canvas" not in links.links:
            errors.append("link: " + name + " → /ide/live-canvas")
        for asset in sorted(Links((source / name).read_text()).assets - links.assets):
            errors.append(f"link: {name} → {asset}")
    for name, expected in ROUTES.items():
        try:
            tree = ast.parse(content.get(name, ""))
        except SyntaxError:
            errors.append("syntax: " + name)
            continue
        routes = set(route_paths(tree))
        for path in sorted(expected - routes):
            errors.append("route: " + path)
        for fn in {"app/main.py": ["register_live_conversation", "register_experimental_planning"],
                   "app/live_conversation.py": ["live_threads.register", "chat_settings.register"]}.get(name, []):
            if not any(isinstance(n, ast.Call) and ast.unparse(n.func) == fn for n in ast.walk(tree)):
                errors.append("registration: " + fn)
    try:
        manifest = json.loads(content["distribution-files.json"])
        for name in files(source):
            if name == "distribution-files.json":
                continue
            groups = ["sdist", "wheel" if name.endswith(".py") else "bound_resources"]
            # Source-only opt-in asset and deployment checker (not application imports).
            if name in {"web/static/offline_airless.js", "scripts/check_live_deployment.py"}:
                groups = ["sdist"]
            for group in groups:
                if name not in manifest[group]:
                    errors.append(f"{group}: {name}")
    except (KeyError, TypeError, ValueError):
        errors.append("invalid: distribution-files.json")
    return errors


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("target", type=Path, help="deployed runtime directory")
    cli.add_argument("--rebot-provider-root", type=Path, help="Explicit external provider directory; digest still required")
    args = cli.parse_args()
    root = Path(__file__).resolve().parents[1]
    problems = check(root, args.target, rebot_provider_root=args.rebot_provider_root)
    for problem in problems:
        print(problem)
    print(f"Live: {len(files(root))} files, {len(problems)} issues")
    raise SystemExit(int(bool(problems)))
