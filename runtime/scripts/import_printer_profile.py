"""Explicit, offline import of an existing supported FDM preset; never runs on startup."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from utils.printer_profile import normalize_print_profile


def import_profile(source: Path, destination: Path) -> None:
    raw = json.loads(source.read_text(encoding="utf-8"))
    if (not isinstance(raw, dict) or raw.get("printer_profile") != "bambulab_x2d_pla_0p4_nozzle"
            or raw.get("storage") != "ftps" or raw.get("nozzle_diameter_mm") != 0.4):
        raise ValueError("Expected a supported 0.4 mm LAN print profile")
    data = json.dumps(normalize_print_profile(raw), ensure_ascii=False, indent=2, allow_nan=False)
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=destination.parent, mode="w", encoding="utf-8") as tmp:
        tmp.write(data + "\n")
        tmp.flush()
        os.fsync(tmp.fileno())
        os.link(tmp.name, destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    import_profile(args.source, args.destination)
