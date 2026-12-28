"""Run the authenticated, local Jupyter workstation in its own classroom directory."""
import argparse
import ast
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Timer
from urllib.parse import urlsplit

from jupyter_server.base.handlers import JupyterHandler
from tornado import web

HERE = Path(__file__).resolve().parent
RUNTIME = HERE.parents[1]
RELATIVE = HERE.relative_to(RUNTIME.parent)
BOOKS = sorted(book.name for book in HERE.glob("[0-9][0-9]_*.ipynb") if not book.name.endswith(".previous.ipynb"))
SOURCES = {
    "read_profile": "workshops/harness/lab_profile.py",
    "compute_inventory": "workshops/harness/lab_profile.py",
    "for_spec": "workspaces/design/domains.py",
    "generate_geometry": "workspaces/design/engine.py",
    "run_study": "workshops/harness/virtual_campaign.py",
    "teaching_curve": "workshops/harness/virtual_campaign.py",
    "allocate": "workshops/harness/virtual_campaign.py",
    "write_study": "reporting/bundle.py",
    "read_study": "workshops/harness/compare.py",
    "mass_sensitivity": "workshops/harness/compare.py",
    "project_request": "agents/harness/profiles.py",
    "compile_profiles": "agents/harness/profiles.py",
    "TurnTrace": "agents/harness/turn_trace.py",
    "observe": "agents/harness/native_session.py",
    "review_cycle": "agents/harness/native_session.py",
    "read_record": "mcp_tools/recorded_review.py",
    "evidence": "mcp_tools/recorded_review.py",
    "create_server": "mcp_tools/recorded_review.py",
    "ground_summary": "agents/harness/native_gateway.py",
    "_harness_decision": "agents/design/execution.py",
    "decide_design": "agents/design/decision.py",
    "DecisionSession": "agents/harness/session.py",
    "Checkpoint": "mcp_tools/operation_checkpoint.py",
    "HarnessCoordinator": "agents/harness/tasks.py",
    "requested": "app/planning_schedule.py",
    "virtual_test_schedule": "app/planning_schedule.py",
    "initial_design_request": "agents/bo/agent.py",
    "write_smooth_gyroid_stl": "mcp_tools/tpms_geometry.py",
    "_try_write_stl_iso_capture_png": "mcp_tools/mock_tools.py",
    "route": "experiments/workcell.py",
    "inspect_specimen_presence": "utils/utm_specimen_presence.py",
    "installation": "graphs/recipe_bindings.py",
    "execute": "graphs/recipe_bindings.py",
    "rehearse": "app/experiment_recipes.py",
    "weigh_fixture": "experiments/disconnected_lab/adapters.py",
    "parse_utm_csv_bytes": "utils/utm_csv.py",
    "loading_work": "experiments/disconnected_lab/sea.py",
    "measure": "agents/analysis/compression_rehearsal.py",
    "evaluate_objective": "objectives/evaluator.py",
    "run_benchmark": "experiments/benchmark.py",
    "ExperimentDB": "knowledge/experiment_db.py",
    "FailureMemory": "knowledge/failure_memory.py",
    "LocalRAGIndex": "knowledge/rag.py",
    "recovery_plan": "policies/guardian_recovery.py",
    "save_checkpoint": "app/run_recovery.py",
    "read_checkpoint": "app/run_recovery.py",
    "claim_recovery": "app/run_recovery.py",
}


class Workshop(JupyterHandler):
    @web.authenticated
    def get(self, section=None):
        self.set_header("Cache-Control", "no-store")
        self.set_header("Referrer-Policy", "no-referrer")
        if self.get_argument("token", None):
            self.redirect("/workshop")
            return
        if section == "state":
            lesson = self.get_argument("lesson")
            if lesson not in {str(i+1) for i in range(len(BOOKS))}:
                raise web.HTTPError(404)
            target = Path(os.environ["AX4LAB_WORKSHOP_FEED"]) / (lesson + ".json")
            if not target.exists():
                return self.finish({})
            self.set_header("Content-Type", "application/json")
            return self.finish(target.read_bytes())
        if section == "source":
            name = self.get_argument("name")
            if name not in SOURCES:
                raise web.HTTPError(404)
            relative = SOURCES[name]
            text = (RUNTIME / relative).read_text(encoding="utf-8")
            node = next(n for n in ast.walk(ast.parse(text)) if getattr(n, "name", "") == name)
            return self.finish({"file": relative, "line": node.lineno,
                                "code": ast.get_source_segment(text, node)})
        if section in ("guide.en.html", "guide.ko.html"):
            self.set_header("Content-Type", "text/html; charset=utf-8")
            return self.finish((RUNTIME / "web/static/tutorials" / section).read_bytes())
        if section in ("main.css", "main.js"):
            self.set_header("Content-Type", "text/css" if section.endswith(".css") else "text/javascript")
            return self.finish((HERE / "web" / section).read_bytes())
        self.set_header("Content-Type", "text/html; charset=utf-8")
        self.finish((HERE / "web/index.html").read_text(encoding="utf-8")
                    .replace("__USE_SCENE__", json.dumps(bool(os.getenv("AX4LAB_WORKSHOP_ORIGIN"))))
                    .replace("__SOURCES__", json.dumps(list(SOURCES)))
                    .replace("__BOOKS__", json.dumps([str(RELATIVE / book) for book in BOOKS])))


def desktop_browser():
    """Snap Firefox cannot read the hidden runtime directory via the HTML file handler."""
    if not os.getenv("BROWSER") and Path("/snap/bin/firefox").exists() and shutil.which("xdg-settings"):
        try:
            default = subprocess.check_output(["xdg-settings", "get", "default-web-browser"],
                                              text=True, timeout=3).strip()
            if default.startswith("firefox"):
                return "firefox"
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def reopen(redirect, browser):
    if browser == "firefox":
        # Keep the private redirect out of the shared notebook tree and URL arguments.
        folder = TemporaryDirectory(prefix="AX4LAB-login-", dir=Path.home())
        local = Path(folder.name) / "index.html"
        shutil.copyfile(redirect, local)
        local.chmod(0o600)
        Timer(12, folder.cleanup).start()
        redirect = local
    webbrowser.get(browser).open(redirect.as_uri())


def _revision(path):
    """Track authored content separately from kernel metadata and student outputs."""
    if path.suffix == ".ipynb":
        try:
            cells = json.loads(path.read_text(encoding="utf-8"))["cells"]
            data = json.dumps([(cell["cell_type"], "".join(cell["source"])) for cell in cells])
            return hashlib.sha256(data.encode()).hexdigest()
        except (KeyError, TypeError, ValueError):
            return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sync_lessons(room, copies):
    """Refresh unchanged working copies on upgrade and keep student edits."""
    index = room / ".ax4lab-lessons.json"
    try:
        previous = json.loads(index.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        previous = {}
    current = {}
    for source in copies:
        relative = source.relative_to(RUNTIME.parent)
        key = relative.as_posix()
        target = room / relative
        revision = _revision(source)
        current[key] = revision
        if target.exists():
            existing = _revision(target)
            if existing == revision or not existing or existing != previous.get(key):
                continue
            if target.suffix == ".ipynb":
                # Preserve results when replacing a notebook with updated lesson text.
                shutil.copyfile(target, target.with_suffix(".previous.ipynb"))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    index.write_text(json.dumps(current, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8931)
    parser.add_argument("--room", type=Path, default=Path(os.getenv("AX4LAB_WORKSHOP_ROOM", Path.home() / "AX4LAB-Workshop")))
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--managed", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    room = args.room.expanduser().resolve()
    from lab_profile import bind_room, initialize, read_profile
    sys.path.insert(0, str(RUNTIME))
    initialize(room, read_profile(room))
    bind_room(room)
    browser = desktop_browser() if not args.no_browser else None
    if not args.no_browser:
        from jupyter_core.paths import jupyter_runtime_dir
        from jupyter_server.serverapp import list_running_servers
        for server in list_running_servers():
            if server["port"] == args.port and Path(server["root_dir"]) == room:
                redirect = Path(jupyter_runtime_dir()) / f"jpserver-{server['pid']}-open.html"
                if redirect.is_file():
                    reopen(redirect, browser)
                    return
    # Mirror the reference hierarchy so relative links work without exposing the checkout.
    topics = ["docs/tutorials/harness_workshop.*.md", "docs/concepts/agent_harness.*.md",
              "system/runtime/agent_harness.md"]
    copies = [HERE / book for book in BOOKS]
    copies.extend(file for pattern in topics for file in RUNTIME.parent.glob(pattern))
    copies.extend(HERE.glob("executed-*.ipynb"))
    sync_lessons(room, copies)
    settings = room / ".lab-settings"
    themes = settings / "@jupyterlab" / "apputils-extension" / "themes.jupyterlab-settings"
    themes.parent.mkdir(parents=True, exist_ok=True)
    if not themes.exists():
        themes.write_text(json.dumps({"theme": "JupyterLab Dark"}))
    news = themes.with_name("notification.jupyterlab-settings")
    if not news.exists():
        news.write_text(json.dumps({"fetchNews": "false", "checkForUpdates": False}))
    tracker = settings / "@jupyterlab" / "notebook-extension" / "tracker.jupyterlab-settings"
    tracker.parent.mkdir(parents=True, exist_ok=True)
    if not tracker.exists():
        tracker.write_text(json.dumps({"codeCellConfig": {"lineWrap": True}}))
    os.environ["JUPYTERLAB_SETTINGS_DIR"] = str(settings)
    os.environ["JUPYTERLAB_WORKSPACES_DIR"] = str(room / ".workspaces")
    os.environ["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]
    os.environ["PYTHONPATH"] = str(HERE)
    # JupyterLab resolves its room-specific settings when the module is imported.
    from jupyterlab.labapp import LabApp
    with TemporaryDirectory(prefix="ax4lab-class-") as folder:
        os.environ["AX4LAB_WORKSHOP_FEED"] = folder
        if args.managed:
            # A managed login goes through AX4LAB. Do not print a bearer URL in its logs.
            os.environ["JUPYTER_TOKEN"] = secrets.token_urlsafe(32)
        app = LabApp.initialize_server(argv=[
            *(["--log-level=30"] if args.managed else []),
            "--no-browser", "--ip=127.0.0.1", f"--port={args.port}", "--ServerApp.port_retries=0",
            f"--ServerApp.root_dir={room}", "--ServerApp.default_url=/workshop",
        ])
        if args.managed:
            os.environ.pop("JUPYTER_TOKEN", None)
            origin = urlsplit(os.environ["AX4LAB_WORKSHOP_ORIGIN"])
            app.identity_provider.cookie_name = f"ax4lab-jupyter-{origin.port}"
            parents = " ".join(f"http://{host}:{origin.port}" for host in ("localhost", "127.0.0.1"))
            headers = app.web_app.settings.setdefault("headers", {})
            headers["Content-Security-Policy"] = "frame-ancestors 'self' " + parents
        app.default_url = "/workshop"
        app.web_app.add_handlers(".*$", [(r"/workshop(?:/(state|source|guide\.(?:en|ko)\.html|main\.js|main\.css))?/?", Workshop)])
        app.open_browser = not args.no_browser and not browser
        if browser:
            # ServerApp writes the authenticated redirect before starting the event loop.
            app.io_loop.add_callback(reopen, Path(app.browser_open_file), browser)
        if not args.managed:
            print(f"AX4LAB · http://127.0.0.1:{app.port}/workshop   ·   {room}", flush=True)
        app.start()


if __name__ == "__main__":
    main()
