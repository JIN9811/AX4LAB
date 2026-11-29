"""Inspect a selected Python installation without importing its packages or executing hooks."""
from __future__ import annotations

import json
import os
from importlib.metadata import Distribution
from pathlib import Path
import re
import tomllib
from urllib.parse import unquote, urlsplit

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version


def _pinned_plugin(value: str) -> tuple[str, Version]:
    requirement = Requirement(value)
    pins = list(requirement.specifier)
    if (requirement.url or requirement.extras or requirement.marker or len(pins) != 1
            or pins[0].operator != "==" or "*" in pins[0].version):
        raise ValueError("Select a distribution with one exact version")
    return requirement.name, Version(pins[0].version)


def _distribution(site: Path, name: str) -> Distribution:
    matches = list(Distribution.discover(name=name, path=[str(site)]))
    if len(matches) != 1:
        raise ValueError("Expected exactly one distribution in the selected environment")
    dist = matches[0]
    if canonicalize_name(dist.metadata.get("Name", "")) != canonicalize_name(name) or not dist.version:
        raise ValueError("Missing or inconsistent distribution metadata")
    return dist


def inspect_environment(report, python: Path, source: Path, plugins: tuple[str, ...]) -> None:
    # Use the entry path. Resolving a venv Python symlink can select the system prefix.
    if (not python.is_absolute() or python.parent.name != "bin"
            or not re.fullmatch(r"python(?:\d+(?:\.\d+)?)?", python.name)
            or not python.is_file() or not os.access(python, os.X_OK)):
        report.fail("LeRobot Python", "Select an absolute executable <prefix>/bin/python in the Linux environment.")
        return
    sites = list(python.parent.parent.glob("lib/python*/site-packages"))
    if len(sites) != 1 or not sites[0].is_dir():
        report.fail("LeRobot Python", "Expected one Python site-packages under the selected Linux prefix.")
        return
    report.ok("LeRobot Python", "Selected executable and local package directory are present.")
    site = sites[0]
    try:
        dist = _distribution(site, "lerobot")
        installed = Version(dist.version)
        with (source / "pyproject.toml").open("rb") as stream:
            project = tomllib.load(stream)["project"]
        if canonicalize_name(project["name"]) != "lerobot" or not (source / "src/lerobot").is_dir():
            raise ValueError("Wrong selected source project")
        declared = Version(project["version"])
    except (KeyError, OSError, TypeError, ValueError):
        report.fail("LeRobot source version", "Unique distribution and static source versions could not be established.")
        return
    (report.ok if installed == declared else report.fail)(
        "LeRobot source version", f"Installed {installed}; selected source declares {declared}.")
    direct = dist.read_text("direct_url.json")
    if direct is None:
        report.warn("LeRobot editable origin", "No direct URL metadata; checkout origin unverified.")
    else:
        record = json.loads(direct)
        if not isinstance(record, dict) or not isinstance(record.get("url"), str):
            report.fail("LeRobot editable origin", "Missing or invalid direct URL metadata.")
            return
        if (record.get("dir_info") or {}).get("editable") is True:
            url = urlsplit(record["url"])
            local = Path(unquote(url.path))
            same = (url.scheme == "file" and url.netloc in {"", "localhost"} and not url.query
                    and not url.fragment and local.is_absolute() and local.resolve() == source.resolve())
            (report.ok if same else report.fail)("LeRobot editable origin",
                "Editable metadata identifies the selected checkout." if same else
                "Editable metadata does not identify the selected local checkout.")
        else:
            report.warn("LeRobot editable origin", "Non-editable installation; checkout origin unverified.")
    for value in plugins:
        try:
            plugin, required = _pinned_plugin(value)
        except ValueError:
            report.fail("LeRobot plugin pin", "Expected a distribution name with one exact version.")
            continue
        name = "LeRobot plugin " + plugin
        try:
            installed_plugin = Version(_distribution(site, plugin).version)
        except (ValueError, OSError):
            report.fail(name, "Selected plugin distribution metadata is absent, ambiguous or invalid.")
            continue
        (report.ok if installed_plugin == required else report.fail)(
            name, f"Installed {installed_plugin}; required {required}.")
