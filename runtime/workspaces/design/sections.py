"""Safe numeric SVG of the accepted mesh's actual mid-width section."""
import hashlib
from pathlib import Path
from utils.source_identity import attest_module_source
attest_module_source(__file__)


def write_planar_section(stl_path: Path, output_path: Path) -> dict:
    import numpy as np
    from mcp_tools.mesh_quality import _load_stl
    mesh = _load_stl(stl_path)
    section = mesh.section(plane_origin=[0,0,0], plane_normal=[0,0,1])
    if section is None:
        raise ValueError("Planar section is empty")
    paths = []
    for vertices in section.discrete:
        if len(vertices) < 4 or not np.isfinite(vertices).all() or not np.allclose(vertices[0], vertices[-1], atol=1e-6):
            raise ValueError("Planar section requires closed finite contours")
        xy = vertices[:,:2]
        paths.append("M" + " L".join(f"{x:.6f},{-y:.6f}" for x,y in xy[:-1]) + " Z")
    if not paths:
        raise ValueError("Planar section has no closed contours")
    lo, hi = mesh.bounds[:,:2]
    width, height = hi-lo
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.6f}mm" height="{height:.6f}mm" '
           f'viewBox="{lo[0]:.6f} {-hi[1]:.6f} {width:.6f} {height:.6f}">'
           '<title>Accepted STL mid-width section (mm)</title>'
           f'<path fill="#46d6dc" fill-rule="evenodd" d="{" ".join(paths)}"/></svg>\n')
    with output_path.open("x", encoding="utf-8") as stream:
        stream.write(svg)
    return {"basename": output_path.name, "size_bytes": output_path.stat().st_size,
            "sha256": hashlib.sha256(output_path.read_bytes()).hexdigest(), "media_type": "image/svg+xml"}
