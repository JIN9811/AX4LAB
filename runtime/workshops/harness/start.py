"""Install the standalone workshop once and start it with its own interpreter."""

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATION = HERE if (HERE / "launch.py").is_file() else HERE / "runtime/workshops/harness"


def install(env, folder):
    python = folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    lock = STATION / "requirements.lock"
    stamp = folder / ".workshop-lock"
    digest = hashlib.sha256(lock.read_bytes()).hexdigest()
    if python.exists() and stamp.is_file() and stamp.read_text() == digest:
        return python
    uv = shutil.which("uv")
    if not python.exists():
        if uv:
            subprocess.run([uv, "venv", "--python", sys.executable, folder], env=env, check=True)
        else:
            subprocess.run([sys.executable, "-m", "venv", folder], env=env, check=True)
    command = [uv, "pip", "install", "--python", python] if uv else [python, "-m", "pip", "install"]
    subprocess.run([*command, "-r", lock], check=True, env=env)
    stamp.write_text(digest)
    return python


def main():
    if sys.version_info < (3, 11):  # noqa: UP036 - check the host before installing dependencies
        raise SystemExit("Use Python 3.11 or newer.")
    env = dict(os.environ)
    for key in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "PYTHONSTARTUP"):
        env.pop(key, None)
    env["PYTHONNOUSERSITE"] = "1"
    cache = Path(env.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    default = cache / "ax4lab" / f"workshop-{sys.version_info.major}.{sys.version_info.minor}"
    python = install(env, Path(env.get("AX4LAB_WORKSHOP_ENV", default)).expanduser().absolute())
    env["PATH"] = str(python.parent) + os.pathsep + env["PATH"]
    args = sys.argv[1:]
    script = STATION / "lab.py"
    if not args or args[0].startswith("--") and args[0] not in ("--help", "--version"):
        args.insert(0, "workshop")
    os.execve(python, [str(python), str(script), *args], env)


if __name__ == "__main__":
    main()
