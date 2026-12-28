"""Set up a laboratory, rehearse a virtual campaign or replay an experiment package."""

import argparse
import json
import os
import sys
import warnings
from pathlib import Path

from lab_profile import Profile, bind_room, compute_inventory, initialize, read_profile

HERE = Path(__file__).resolve().parent
RUNTIME = HERE.parents[1]
sys.path.insert(0, str(RUNTIME))
warnings.filterwarnings("ignore", message='Field name "schema".*', module="experiments.schemas")


def doctor(profile, resources, check_model=False):
    from agents.harness.native_session import executable
    from app.experiment_recipes import installation
    from workspaces.design.domains import DomainRegistry

    registry = DomainRegistry()
    owners = installation()
    report = {
        "python": sys.version.split()[0],
        "compute": compute_inventory(),
        "lab": profile.name,
        "design": profile.domain,
        "domains": [p["id"] for p in registry.packages()],
        "graph": owners["graph"],
        "bindings": list(owners["bindings"]),
        "devices": {**profile.printers, "scale": profile.scale, "utm": profile.utm},
        "installation_keys": list(resources.provenance),
        "reviewer": bool(executable()),
        "model": profile.model or "recorded turns",
        "campaign": "CPU · synthetic · no device transport",
    }
    if check_model:
        import httpx

        if not profile.base_url:
            raise ValueError("Set base_url and model in lab.json first.")
        token = os.getenv("AX4LAB_WORKSHOP_TOKEN")
        try:
            response = httpx.get(
                profile.base_url.rstrip("/") + "/models",
                headers={"Authorization": "Bearer " + token} if token else {},
                timeout=5,
                trust_env=False,
            )
            response.raise_for_status()
            models = response.json()["data"]
            if not isinstance(models, list):
                raise TypeError("Expected a list of models.")
        except httpx.HTTPStatusError as exc:
            raise ValueError(f"Model inventory returned HTTP {exc.response.status_code}.") from None
        except httpx.HTTPError as exc:
            raise ValueError(
                f"Cannot reach the model inventory ({type(exc).__name__}). Check base_url."
            ) from None
        except (KeyError, TypeError, ValueError):
            raise ValueError(
                "Expected the model list at base_url/models. Check the /v1 suffix."
            ) from None
        if not any(isinstance(m, dict) and m.get("id") == profile.model for m in models):
            raise ValueError("The configured model is missing from the endpoint.")
        report["model_check"] = "listed"
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, help_text):
        item = commands.add_parser(name, help=help_text)
        item.add_argument("--room", type=Path, default=Path.home() / "AX4LAB-Workshop")
        return item

    init = command("init", "Create a room with its own profile and resource paths")
    init.add_argument("--name", default="Teaching lab")
    init.add_argument("--model", default="")
    init.add_argument("--base-url", default="")
    init.add_argument("--printers", nargs="+", metavar="NAME")
    run = command("run", "Run a synthetic campaign and export a reproduction ZIP")
    for option in (init, run):
        option.add_argument("--domain", choices=("gyroid", "airless_straight"))
        for key in ("lhs", "bo", "seed"):
            option.add_argument("--" + key, type=int)
    run.add_argument("--meshes", action="store_true")
    report = command("replay", "Rebuild a ZIP and compare a mass correction")
    report.add_argument("archive", type=Path)
    report.add_argument("--mass-factor", type=float, default=1.1)
    command("doctor", "Show compute resources, installed bridges and model selection").add_argument(
        "--check-model", action="store_true", help="Query the selected model inventory"
    )
    workshop = command("workshop", "Open a local Jupyter workshop")
    workshop.add_argument("--port", type=int, default=8931)
    workshop.add_argument("--no-browser", action="store_true")
    command("control", "Open the full application in this room from an installed Linux checkout")
    args = parser.parse_args()
    room = args.room.expanduser().resolve()
    if args.command == "init":
        if (room / "lab.json").exists():
            parser.error("This room already has a lab.json. Edit it or choose a new --room.")
        selected = {
            k: v for k, v in vars(args).items() if k in Profile.model_fields and v is not None
        }
        if args.printers:
            if len(args.printers) > 2:
                parser.error("The workcell has left and right printer stations.")
            selected["printers"] = dict(zip(("left", "right"), args.printers))
        initialize(room, Profile(**selected))
        print(room / "lab.json")
        return
    if args.command == "replay":
        from compare import replay

        folder, matches, rows = replay(args.archive, room / "results", args.mass_factor)
        print(
            folder,
            f"· {sum(matches.values())}/{len(matches)} outputs identical · {len(rows)} sensitivity rows",
        )
        if not all(matches.values()):
            print(
                "Output differences recorded in comparison.json. Check the analysis version.",
                file=sys.stderr,
            )
            return 1
        return
    profile = read_profile(room)
    initialize(room, profile)
    resources = bind_room(room)
    if args.command == "doctor":
        print(
            json.dumps(doctor(profile, resources, args.check_model), indent=2, ensure_ascii=False)
        )
    elif args.command == "control":
        launcher = RUNTIME / "install/run_local.sh"
        if not launcher.is_file():
            parser.error("The full application requires an installed AX4LAB source checkout.")
        os.execvp("bash", ["bash", str(launcher)])
    elif args.command == "run":
        from virtual_campaign import run_study

        settings = {
            k: v for k, v in vars(args).items() if k in Profile.model_fields and v is not None
        }
        live = Profile.model_validate(profile.model_dump() | settings)

        def progress(t):
            print(
                t["specimen_id"],
                t["design"]["recipe"]["generation_strategy"],
                t["schedule"]["printer"],
                t["measurement"]["score"],
                "J/g",
                flush=True,
            )

        root, result = run_study(live, room / "results", meshes=args.meshes, progress=progress)
        print(
            root,
            f"· {result['included']} synthetic scores · {result['trials'][-1]['schedule']['test_end_min']} virtual minutes",
        )
    elif args.command == "workshop":
        flags = ["--room", str(room), "--port", str(args.port)]
        if args.no_browser:
            flags.append("--no-browser")
        os.execv(sys.executable, [sys.executable, str(HERE / "launch.py"), *flags])


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError) as error:
        sys.exit(str(error))
