"""Read-only RViz process detection, shared by host tests and container checks."""
from pathlib import Path


def find_rviz_pid(proc_root=Path('/proc')):
    # Launch-started RViz has no CLI pid file. Match its executable and config.
    for folder in sorted(proc_root.glob('[0-9]*'),key=lambda p:int(p.name)):
        try:args=(folder/'cmdline').read_bytes().decode().split('\0')
        except (OSError,UnicodeError):continue
        if args and Path(args[0]).name=='rviz2' and '/workspace/config/grasp-search.rviz' in args:
            return int(folder.name)
    return None
