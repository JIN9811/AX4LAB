"""Serialize planning geometry and preview artifacts."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any
from mcp_tools.tpms_geometry import generate_gyroid_stl_text, write_smooth_gyroid_stl


class PlanningGeometry:
    def _write_planning_artifacts(
        self,
        experiment_spec: dict[str, Any],
        *,
        specimen_result: dict[str, Any] | None = None,
        publication: dict[str, Any] | None = None,
        campaign_identity: tuple[str, str] | None = None,
    ) -> dict[str, str]:
        """Create planning artifacts and prefer real specimen results when available."""
        specimen_id = self._safe_artifact_segment(str(experiment_spec["specimen_id"]))
        run_id = campaign_identity[0] if campaign_identity else self._state.run_id
        artifact_dir = self._deps.run_root / run_id / "planning" / specimen_id
        from workspaces.design.planning_archive import write_archive
        from workspaces.design.campaign import is_campaign
        if is_campaign(experiment_spec):
            from workspaces.design.jobs import contained
            from utils.agent_artifact_archive import _safe
            if _safe(experiment_spec["specimen_id"]) != specimen_id or _safe(run_id) != run_id:
                raise ValueError("Invalid campaign identity")
            contained(self._deps.run_root, artifact_dir)
        binding = {}
        reference_only = (experiment_spec.get("existing_specimen") is True
                          and experiment_spec.get("geometry_role") == "reference_only"
                          and experiment_spec.get("geometry_receipt") is None)

        def publish(folder):
            if reference_only:
                # No fabricated mesh exists for a staged specimen. Preserve the
                # reviewed dimensions and task in the same locked run archive.
                folder.mkdir(parents=True, exist_ok=True)
                (folder / "experiment_spec.json").write_text(
                    json.dumps(experiment_spec, ensure_ascii=True, indent=2), encoding="utf-8")
                return
            binding.update(self._write_planning_files(folder, experiment_spec, specimen_result,
                                                     campaign_identity=campaign_identity) or {})

        write_archive(artifact_dir, experiment_spec, publish, publication=publication)
        spec_path = artifact_dir / "experiment_spec.json"
        stl_path = artifact_dir / "specimen.stl"
        preview_path = artifact_dir / ("specimen_preview.png" if "geometry_request" in experiment_spec else "specimen_preview.svg")
        base = f"/api/planning/artifacts/{run_id}/{specimen_id}"
        if reference_only:
            return {"experiment_spec_path": str(spec_path), "experiment_spec_url": f"{base}/experiment_spec.json"}
        return {
            **binding,
            "stl_path": str(stl_path),
            "preview_image_path": str(preview_path),
            "experiment_spec_path": str(spec_path),
            "stl_url": f"{base}/specimen.stl",
            **({"original_stl_url": f"{base}/geometry_original.stl"}
               if experiment_spec.get("boundary_cleanup") is True and (artifact_dir / "geometry_original.stl").is_file() else {}),
            "preview_url": f"{base}/{preview_path.name}",
            "experiment_spec_url": f"{base}/experiment_spec.json",
        }

    def _write_planning_files(self, artifact_dir, experiment_spec, specimen_result, *, campaign_identity=None):
        artifact_dir.mkdir(parents=True, exist_ok=True)

        stl_path = artifact_dir / "specimen.stl"
        preview_path = artifact_dir / "specimen_preview.svg"
        spec_path = artifact_dir / "experiment_spec.json"
        specimen_paths = specimen_result or {}
        if "geometry_request" in experiment_spec:
            from agents.design.geometry_adapter import verified_geometry, verified_preview
            from workspaces.design.catalog import DesignCatalog
            specimen_paths = verified_geometry(self._state, self._deps.agent_context, experiment_spec, DesignCatalog())
            if specimen_paths is None:
                raise ValueError("Planning requires a verified final geometry receipt")
            verified_preview(specimen_paths)
            preview_path = artifact_dir / "specimen_preview.png"
        source_stl = None
        source_preview = None
        source_stl_candidate = specimen_paths.get("stl_path")
        source_preview_candidate = specimen_paths.get("preview_image_path")
        if isinstance(source_stl_candidate, str) and source_stl_candidate.strip():
            source_stl = Path(source_stl_candidate).expanduser()
        if isinstance(source_preview_candidate, str) and source_preview_candidate.strip():
            source_preview = Path(source_preview_candidate).expanduser()

        archive_spec = experiment_spec
        from workspaces.design.campaign import TOKEN, is_campaign, publish_receipt
        flat_gyroid = is_campaign(experiment_spec)
        binding = {}
        receipt = specimen_paths.get("design_workspace_receipt") if flat_gyroid else None
        if flat_gyroid:
            from workspaces.design.campaign import campaign_stl_export, write_campaign_gyroid
            run, experiment = campaign_identity or (self._state.run_id, self._state.experiment_id)
            scoped = {**experiment_spec, "run_id": run, "experiment_id": experiment}
            from workspaces.design.campaign import CANDIDATE, RECEIPT, read_candidate, read_publication
            if (TOKEN in experiment_spec or (artifact_dir / RECEIPT).exists()
                    or (spec_path.is_file() and TOKEN in json.loads(spec_path.read_bytes()))):
                published, proof, digest = read_publication(artifact_dir, scoped)
                if specimen_result is not None:
                    if receipt != published or source_stl is None:
                        raise ValueError("Missing or conflicting bound Design receipt in fabrication result")
                    if campaign_stl_export(source_stl, scoped, receipt) != proof:
                        raise ValueError("Fabricated STL differs from the published Design")
                return {TOKEN: digest}
            if CANDIDATE in experiment_spec:
                source_stl, receipt, _ = read_candidate(artifact_dir.parents[1], scoped)
        if source_stl is None or not source_stl.exists():
            if receipt is not None:
                raise ValueError("Source STL for the Design Workspace receipt is missing")
            source_stl = stl_path
            if flat_gyroid:
                receipt = write_campaign_gyroid(source_stl, scoped)
            else:
                self._write_planning_stl(source_stl, experiment_spec)
        if receipt is not None:
            proof = campaign_stl_export(source_stl, scoped, receipt)
            binding[TOKEN] = publish_receipt(artifact_dir, scoped, receipt)
            archive_spec = {**experiment_spec, **binding, "design_workspace_export": {**proof, **binding}}
            if "original_stl_sha256" in proof and source_stl != stl_path:
                shutil.copy2(source_stl.with_name("geometry_original.stl"), artifact_dir / "geometry_original.stl")
        if source_preview is None or not source_preview.exists():
            source_preview = preview_path
            source_preview.write_text(self._preview_svg(experiment_spec), encoding="utf-8")

        if source_stl != stl_path:
            shutil.copy2(source_stl, stl_path)
        if source_preview != preview_path:
            shutil.copy2(source_preview, preview_path)

        spec_path.write_text(json.dumps(archive_spec, ensure_ascii=True, indent=2), encoding="utf-8")
        return binding

    @staticmethod
    def _write_planning_stl(stl_path: Path, experiment_spec: dict[str, Any]) -> None:
        """Write planning STL with the same smooth/cleanup path as specimen generation."""
        geometry = str(experiment_spec.get("geometry_type", "")).strip()
        name = str(experiment_spec.get("specimen_id", "specimen"))
        size = experiment_spec.get("specimen_size_mm", [30.0, 30.0, 30.0])
        if geometry == "gyroid":
            metadata = write_smooth_gyroid_stl(
                stl_path=stl_path,
                name=name,
                specimen_size_mm=size,
                cell_size_mm=float(experiment_spec.get("cell_size_mm", 5.0)),
                wall_thickness_mm=float(experiment_spec.get("wall_thickness_mm", 1.2)),
                relative_density=float(experiment_spec.get("relative_density", 0.32)),
                anisotropy_ratio=float(experiment_spec.get("anisotropy_ratio", 1.0)),
                orientation_deg=float(experiment_spec.get("orientation_deg", 0.0)),
                defect_seed=int(experiment_spec.get("defect_seed", 1)),
                defect_ratio=float(experiment_spec.get("defect_ratio", 0.0)),
                skin_thickness_mm=float(experiment_spec.get("skin_thickness_mm", 0.0)),
                top_bottom_cap=bool(experiment_spec.get("top_bottom_cap", False)),
                top_cap_enabled=experiment_spec.get("top_cap_enabled"),
                bottom_cap_enabled=experiment_spec.get("bottom_cap_enabled"),
                tpms_thickness=experiment_spec.get("tpms_thickness"),
                resolution=max(72, min(96, int(experiment_spec.get("tpms_resolution", 72) or 72))),
            )
            if metadata is not None:
                return
        stl_path.write_text(PlanningGeometry._planning_stl(experiment_spec), encoding="utf-8")

    @staticmethod
    def _safe_artifact_segment(value: str) -> str:
        """Return a filesystem and URL-safe artifact path segment."""
        safe = re.sub(r"[^a-zA-Z0-9_.-]+", "-", value).strip(".-")
        return safe or "artifact"

    @staticmethod
    def _planning_stl(experiment_spec: dict[str, Any]) -> str:
        """Generate a lightweight ASCII STL that reflects the selected planning geometry."""
        geometry = str(experiment_spec.get("geometry_type", "")).strip()
        name = str(experiment_spec.get("specimen_id", "specimen"))
        size = experiment_spec.get("specimen_size_mm", [30.0, 30.0, 30.0])
        if geometry == "gyroid":
            stl_text, _metadata = generate_gyroid_stl_text(
                name=name,
                specimen_size_mm=size,
                cell_size_mm=float(experiment_spec.get("cell_size_mm", 7.5)),
                wall_thickness_mm=float(experiment_spec.get("wall_thickness_mm", 1.2)),
                relative_density=float(experiment_spec.get("relative_density", 0.32)),
                anisotropy_ratio=float(experiment_spec.get("anisotropy_ratio", 1.0)),
                orientation_deg=float(experiment_spec.get("orientation_deg", 0.0)),
                defect_seed=int(experiment_spec.get("defect_seed", 1)),
                defect_ratio=float(experiment_spec.get("defect_ratio", 0.0)),
                skin_thickness_mm=float(experiment_spec.get("skin_thickness_mm", 0.0)),
                top_bottom_cap=bool(experiment_spec.get("top_bottom_cap", False)),
                top_cap_enabled=experiment_spec.get("top_cap_enabled"),
                bottom_cap_enabled=experiment_spec.get("bottom_cap_enabled"),
                tpms_thickness=experiment_spec.get("tpms_thickness"),
                resolution=max(72, min(96, int(experiment_spec.get("tpms_resolution", 72) or 72))),
            )
            return stl_text
        if geometry == "auxetic_reentrant":
            return PlanningGeometry._auxetic_reentrant_stl(
                name=name,
                size=size,
                cell_size=float(experiment_spec.get("cell_size_mm", 7.5)),
                wall=float(experiment_spec.get("wall_thickness_mm", 1.2)),
                cap=bool(experiment_spec.get("top_bottom_cap", False)),
            )
        if geometry.startswith("lattice"):
            return PlanningGeometry._lattice_stl(
                name=name,
                size=size,
                cell_size=float(experiment_spec.get("cell_size_mm", 7.5)),
                wall=float(experiment_spec.get("wall_thickness_mm", 1.2)),
                cap=bool(experiment_spec.get("top_bottom_cap", False)),
            )
        return PlanningGeometry._box_stl(name, size)

    @staticmethod
    def _box_stl(name: str, size: list[float]) -> str:
        """Generate a simple ASCII STL box placeholder for planning visualization."""
        x, y, z = [max(float(item), 1.0) for item in size]
        return PlanningGeometry._cuboids_stl(name, [(-x / 2.0, x / 2.0, -y / 2.0, y / 2.0, -z / 2.0, z / 2.0)])

    @staticmethod
    def _lattice_stl(*, name: str, size: Any, cell_size: float, wall: float, cap: bool) -> str:
        """Generate an axis-strut BCC-style lattice STL for immediate planning visualization."""
        x, y, z = [max(float(item), 1.0) for item in PlanningGeometry._vector3_value(size, [30.0, 30.0, 30.0])]
        hx, hy, hz = x / 2.0, y / 2.0, z / 2.0
        strut = max(0.6, min(float(wall), min(x, y, z) / 8.0))
        cell = max(float(cell_size), strut * 3.0)
        cells = max(2, min(4, round(min(x, y, z) / cell)))

        def positions(length: float) -> list[float]:
            half = length / 2.0
            step = length / cells
            return [round(-half + step * idx, 6) for idx in range(cells + 1)]

        xs = positions(x)
        ys = positions(y)
        zs = positions(z)

        def clipped(center: float, half_width: float, low: float, high: float) -> tuple[float, float]:
            return max(low, center - half_width), min(high, center + half_width)

        cuboids: list[tuple[float, float, float, float, float, float]] = []
        h = strut / 2.0
        for yy in ys:
            y0, y1 = clipped(yy, h, -hy, hy)
            for zz in zs:
                z0, z1 = clipped(zz, h, -hz, hz)
                cuboids.append((-hx, hx, y0, y1, z0, z1))
        for xx in xs:
            x0, x1 = clipped(xx, h, -hx, hx)
            for zz in zs:
                z0, z1 = clipped(zz, h, -hz, hz)
                cuboids.append((x0, x1, -hy, hy, z0, z1))
        for xx in xs:
            x0, x1 = clipped(xx, h, -hx, hx)
            for yy in ys:
                y0, y1 = clipped(yy, h, -hy, hy)
                cuboids.append((x0, x1, y0, y1, -hz, hz))
        if cap:
            cap_thickness = max(0.6, min(strut, z / 12.0))
            cuboids.append((-hx, hx, -hy, hy, -hz, -hz + cap_thickness))
            cuboids.append((-hx, hx, -hy, hy, hz - cap_thickness, hz))
        return PlanningGeometry._cuboids_stl(name, cuboids)

    @staticmethod
    def _auxetic_reentrant_stl(*, name: str, size: Any, cell_size: float, wall: float, cap: bool) -> str:
        """Generate a lightweight re-entrant auxetic (zigzag ligament) STL."""
        x, y, z = [max(float(item), 1.0) for item in PlanningGeometry._vector3_value(size, [30.0, 30.0, 30.0])]
        hx, hy, hz = x / 2.0, y / 2.0, z / 2.0
        strut = max(0.6, min(float(wall), min(x, y, z) / 10.0))
        cell = max(float(cell_size), strut * 4.0)
        cols = max(2, min(6, round(x / cell)))
        rows = max(2, min(6, round(y / cell)))
        pitch_x = x / cols
        pitch_y = y / rows
        amp = max(strut * 1.2, min(pitch_x * 0.28, pitch_y * 0.28))
        amp = min(amp, pitch_x * 0.4)

        z0, z1 = -hz, hz
        cuboids: list[tuple[float, float, float, float, float, float]] = []
        bounds = (-hx, hx, -hy, hy)

        def add_segment(x0: float, y0: float, x1: float, y1: float, *, steps: int = 1) -> None:
            PlanningGeometry._append_xy_segment_cuboids(
                cuboids=cuboids,
                x0=x0,
                y0=y0,
                x1=x1,
                y1=y1,
                strut=strut,
                z0=z0,
                z1=z1,
                steps=steps,
                bounds=bounds,
            )

        # Perimeter frame.
        add_segment(-hx, -hy, hx, -hy)
        add_segment(-hx, hy, hx, hy)
        add_segment(-hx, -hy, -hx, hy)
        add_segment(hx, -hy, hx, hy)

        base_x = [(-hx + pitch_x * idx) for idx in range(cols + 1)]
        row_nodes: list[tuple[float, list[float]]] = []
        for row in range(rows + 1):
            y_coord = -hy + pitch_y * row
            shift = amp if row % 2 else -amp
            nodes: list[float] = []
            for col, x_coord in enumerate(base_x):
                shifted = x_coord
                if 0 < col < cols:
                    shifted += shift
                shifted = max(-hx + strut * 0.7, min(hx - strut * 0.7, shifted))
                nodes.append(shifted)
            row_nodes.append((y_coord, nodes))

        # Horizontal ligaments in each row.
        for y_coord, nodes in row_nodes:
            for col in range(cols):
                add_segment(nodes[col], y_coord, nodes[col + 1], y_coord)

        # Re-entrant diagonals between alternating rows.
        for row in range(rows):
            y0_row, nodes0 = row_nodes[row]
            y1_row, nodes1 = row_nodes[row + 1]
            for col in range(1, cols):
                add_segment(nodes0[col], y0_row, nodes1[col], y1_row, steps=4)

        if cap:
            cap_thickness = max(0.6, min(strut, z / 14.0))
            cuboids.append((-hx, hx, -hy, hy, -hz, -hz + cap_thickness))
            cuboids.append((-hx, hx, -hy, hy, hz - cap_thickness, hz))

        return PlanningGeometry._cuboids_stl(name, cuboids)

    @staticmethod
    def _append_xy_segment_cuboids(
        *,
        cuboids: list[tuple[float, float, float, float, float, float]],
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        strut: float,
        z0: float,
        z1: float,
        steps: int,
        bounds: tuple[float, float, float, float],
    ) -> None:
        """Append one XY segment (optionally staircase-subdivided) as cuboids."""
        min_x, max_x, min_y, max_y = bounds
        parts = max(1, int(steps))
        for idx in range(parts):
            t0 = idx / parts
            t1 = (idx + 1) / parts
            xa = x0 + (x1 - x0) * t0
            xb = x0 + (x1 - x0) * t1
            ya = y0 + (y1 - y0) * t0
            yb = y0 + (y1 - y0) * t1
            cx = (xa + xb) / 2.0
            cy = (ya + yb) / 2.0
            lx = abs(xb - xa) + strut
            ly = abs(yb - ya) + strut

            ax0 = max(min_x, cx - lx / 2.0)
            ax1 = min(max_x, cx + lx / 2.0)
            ay0 = max(min_y, cy - ly / 2.0)
            ay1 = min(max_y, cy + ly / 2.0)
            if (ax1 - ax0) < 0.05 or (ay1 - ay0) < 0.05 or (z1 - z0) < 0.05:
                continue
            cuboids.append((ax0, ax1, ay0, ay1, z0, z1))

    @staticmethod
    def _cuboids_stl(name: str, cuboids: list[tuple[float, float, float, float, float, float]]) -> str:
        """Generate one ASCII STL from multiple axis-aligned cuboids."""
        lines = [f"solid {name}"]
        for cuboid in cuboids:
            lines.extend(PlanningGeometry._cuboid_facets(*cuboid))
        lines.append(f"endsolid {name}")
        return "\n".join(lines) + "\n"

    @staticmethod
    def _cuboid_facets(x0: float, x1: float, y0: float, y1: float, z0: float, z1: float) -> list[str]:
        """Return ASCII STL facets for one axis-aligned cuboid."""
        v = [
            (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
            (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
        ]
        faces = [
            (0, 1, 2), (0, 2, 3), (4, 6, 5), (4, 7, 6),
            (0, 4, 5), (0, 5, 1), (1, 5, 6), (1, 6, 2),
            (2, 6, 7), (2, 7, 3), (3, 7, 4), (3, 4, 0),
        ]
        lines: list[str] = []
        for a, b, c in faces:
            lines.extend(
                [
                    "  facet normal 0 0 0",
                    "    outer loop",
                    f"      vertex {v[a][0]:.6f} {v[a][1]:.6f} {v[a][2]:.6f}",
                    f"      vertex {v[b][0]:.6f} {v[b][1]:.6f} {v[b][2]:.6f}",
                    f"      vertex {v[c][0]:.6f} {v[c][1]:.6f} {v[c][2]:.6f}",
                    "    endloop",
                    "  endfacet",
                ]
            )
        return lines

    @staticmethod
    def _vector3_value(value: Any, default: list[float]) -> list[float]:
        """Convert a loose value into a numeric 3-vector."""
        if not isinstance(value, list) or len(value) != 3:
            return list(default)
        out: list[float] = []
        for idx, item in enumerate(value):
            try:
                out.append(float(item))
            except (TypeError, ValueError):
                out.append(float(default[idx]))
        return out

    @staticmethod
    def _preview_svg(experiment_spec: dict[str, Any]) -> str:
        """Create a lightweight SVG preview card for chat display."""
        specimen_id = str(experiment_spec.get("specimen_id", "specimen"))
        geometry = str(experiment_spec.get("geometry_type", "geometry"))
        size = experiment_spec.get("specimen_size_mm", [30, 30, 30])
        density = max(0.05, min(0.85, float(experiment_spec.get("relative_density", 0.32) or 0.32)))
        wall = max(0.05, float(experiment_spec.get("wall_thickness_mm", 1.2) or 1.2))
        orientation = float(experiment_spec.get("orientation_deg", 0.0) or 0.0)
        tpms_t = float(experiment_spec.get("tpms_thickness", 0.0) or 0.0)
        if geometry.startswith("lattice"):
            internal = """
  <g stroke="#1436b3" stroke-width="3" opacity="0.72">
    <path d="M92 108 H310 M92 160 H310 M92 212 H310 M92 264 H310"/>
    <path d="M92 108 V264 M146 108 V264 M200 108 V264 M254 108 V264 M310 108 V264"/>
    <path d="M345 124 L430 170 M345 176 L430 222 M345 228 L430 274"/>
    <path d="M310 108 L395 154 M310 160 L395 206 M310 212 L395 258"/>
    <path d="M92 108 L177 154 M146 108 L231 154 M200 108 L285 154 M254 108 L339 154"/>
  </g>
"""
        elif geometry == "auxetic_reentrant":
            internal = """
  <g stroke="#1436b3" stroke-width="3" opacity="0.78" fill="none">
    <path d="M92 110 L146 146 L200 110 L254 146 L310 110"/>
    <path d="M92 164 L146 200 L200 164 L254 200 L310 164"/>
    <path d="M92 218 L146 254 L200 218 L254 254 L310 218"/>
    <path d="M146 146 L146 200 M200 110 L200 164 M254 146 L254 200"/>
    <path d="M345 126 L396 160 L430 126 M345 182 L396 216 L430 182 M345 238 L396 272 L430 238"/>
  </g>
"""
        elif geometry == "gyroid":
            stroke = round(1.8 + density * 5.0 + min(1.6, wall * 0.25), 2)
            amp = round(34.0 + density * 34.0 + min(12.0, tpms_t * 18.0), 2)
            phase = round((orientation % 90.0) / 90.0 * 42.0, 2)
            internal = f"""
  <g stroke="#1436b3" stroke-width="{stroke}" opacity="0.78" fill="none" stroke-linecap="round">
    <path d="M92 {128 - phase * 0.20:.1f} C138 {128 - amp:.1f} 184 {128 + amp:.1f} 230 {128 - phase * 0.10:.1f} S320 {128 - amp:.1f} 366 {128 + phase * 0.15:.1f}"/>
    <path d="M92 {180 + phase * 0.08:.1f} C138 {180 - amp * 0.82:.1f} 184 {180 + amp * 0.82:.1f} 230 {180 + phase * 0.10:.1f} S320 {180 - amp * 0.82:.1f} 366 {180 - phase * 0.12:.1f}"/>
    <path d="M92 {232 + phase * 0.18:.1f} C138 {232 - amp * 0.72:.1f} 184 {232 + amp * 0.72:.1f} 230 {232 + phase * 0.16:.1f} S320 {232 - amp * 0.72:.1f} 366 {232 - phase * 0.20:.1f}"/>
    <path d="M112 {108 + phase * 0.28:.1f} C168 {164 - amp * 0.22:.1f} 252 {74 + phase * 0.20:.1f} 312 {130 + amp * 0.15:.1f} S388 {230 - phase * 0.18:.1f} 430 {168 + phase * 0.24:.1f}"/>
    <path d="M128 {270 - phase * 0.25:.1f} C186 {214 + amp * 0.12:.1f} 250 {304 - phase * 0.16:.1f} 318 {244 - amp * 0.10:.1f} S392 {144 + phase * 0.18:.1f} 430 {210 - phase * 0.20:.1f}"/>
    <path d="M345 {126 + phase * 0.18:.1f} C384 {96 + amp * 0.08:.1f} 406 {178 - phase * 0.18:.1f} 430 {148 + phase * 0.12:.1f} M345 {190 - phase * 0.14:.1f} C384 {160 + amp * 0.08:.1f} 406 {242 - phase * 0.14:.1f} 430 {212 + phase * 0.10:.1f} M345 {252 + phase * 0.10:.1f} C384 {222 + amp * 0.08:.1f} 406 {304 - phase * 0.10:.1f} 430 {274 - phase * 0.08:.1f}"/>
  </g>
"""
        else:
            internal = ""
        return f"""<svg xmlns="http://www.w3.org/2000/svg" width="720" height="420" viewBox="0 0 720 420">
  <rect width="720" height="420" rx="28" fill="#f5f8ff"/>
  <rect x="70" y="80" width="260" height="220" rx="18" fill="#dfe9ff" fill-opacity="0.42" stroke="#1436b3" stroke-width="4"/>
  <path d="M330 80 L430 135 L430 350 L330 300 Z" fill="#b9ccff" fill-opacity="0.42" stroke="#1436b3" stroke-width="4"/>
  <path d="M70 80 L170 135 L430 135 L330 80 Z" fill="#edf3ff" fill-opacity="0.7" stroke="#1436b3" stroke-width="4"/>
{internal}
  <text x="470" y="135" font-family="monospace" font-size="22" fill="#1436b3">{geometry}</text>
  <text x="470" y="176" font-family="monospace" font-size="16" fill="#091225">{specimen_id}</text>
  <text x="470" y="215" font-family="monospace" font-size="16" fill="#5a6883">size={size}</text>
  <text x="470" y="252" font-family="monospace" font-size="16" fill="#5a6883">rho={density:.3f} wall={wall:.3f}</text>
  <text x="470" y="289" font-family="monospace" font-size="16" fill="#5a6883">orient={orientation:.1f} tpms={tpms_t:.3f}</text>
</svg>
"""

    def planning_artifact_path(self, run_id: str, specimen_id: str, filename: str) -> Path:
        """Resolve a planning artifact path under run_root."""
        safe_run = self._safe_artifact_segment(run_id)
        safe_specimen = self._safe_artifact_segment(specimen_id)
        safe_filename = self._safe_artifact_segment(filename)
        allowed = {"specimen.stl", "geometry_original.stl", "specimen_preview.svg", "specimen_preview.png", "experiment_spec.json", "fem_contour.svg", "cae_report.json"}
        if safe_filename not in allowed:
            raise ValueError(f"Unsupported planning artifact: {filename}")
        run_root = self._deps.run_root.resolve()
        planning_path = (self._deps.run_root / safe_run / "planning" / safe_specimen / safe_filename).resolve()
        if planning_path.exists():
            path = planning_path
        else:
            specimens_path = (self._deps.run_root / safe_run / "specimens" / safe_specimen / safe_filename).resolve()
            if specimens_path.exists():
                path = specimens_path
            else:
                # Preserve previous behavior for missing files while returning a deterministic path.
                path = planning_path
        if not path.is_relative_to(run_root):
            raise ValueError("Planning artifact path escapes run root.")
        return path
