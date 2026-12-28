"""Read-only archive routes: deliberately no controller/device dependency."""
import json
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse

from utils.run_review import safe_child


def review_router(root: Path, templates, *, paths=None, module_lookup=None):
    router = APIRouter()
    root = Path(root).resolve()

    def archive(run_id):
        return safe_child(safe_child(root, run_id), "review")

    def read(path):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise HTTPException(404, "Not recorded")

    @router.get("/replay")
    def page(request: Request):
        origin = str(request.base_url).rstrip("/")
        response = templates.TemplateResponse(request=request, name="planning.html",
            context={"title": "Replay GUI", "replay": True})
        # Defense in depth: shared LIVE renderers cannot reach control/camera APIs,
        # even through an image, form, websocket, or a future accidental fetch.
        response.headers["Content-Security-Policy"] = (
            f"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
            f"connect-src {origin}/api/review/ {origin}/static/ {origin}/module-assets/; "
            f"img-src data: blob: {origin}/static/ {origin}/api/review/; "
            "media-src 'none'; frame-src 'none'; object-src 'none'; form-action 'none'; worker-src 'none'; base-uri 'self'")
        return response

    @router.get("/api/review/layout")
    def layout():
        # Same installed frontend packages, not live runtime state or devices.
        from utils.run_review import AGENTS
        agents = []
        package_root = (paths.runtime_root if paths is not None else Path(__file__).resolve().parents[1]) / "agents"
        for owner in AGENTS:
            source = package_root / owner / "frontend" / "live_report.js"
            item = {"id": owner, "stage": owner, "module_id": owner, "enabled": True}
            if source.is_file():
                namespace = re.search(r"global\.(AX4LAB\w+UI)\s*=", source.read_text())
                if namespace:
                    item["implementation"] = {"frontend": {"asset_url": f"/module-assets/{owner}/live_report.js",
                        "namespace": namespace[1], "factory": "createFrontend", "report_api": f"/api/agents/{owner}/report"}}
            agents.append(item)
        return {"ok": True, "agents": agents}

    @router.get("/api/review/{run_id}/layout/{digest}")
    def recorded_layout(run_id: str, digest: str):
        from app.live_presentation import valid_layout
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise HTTPException(404, "Not recorded")
        try:
            path = safe_child(archive(run_id), f"layout-{digest}.json")
            if path.stat().st_size > 65536:
                raise ValueError()
            saved = read(path)
            if not valid_layout(saved, run_id) or saved["layout_digest"] != digest:
                raise ValueError()
        except (OSError, ValueError, RecursionError):
            raise HTTPException(404, "Not recorded")
        # Resolve code from the installation, never from an archive. No graph
        # activation or runtime checks are needed to show historical evidence.
        owners = {item["id"]: item for item in saved["owners"]}
        agents = []
        for owner in dict.fromkeys(["orchestrator", *owners, "knowledge", "guardian"]):
            item = {"id": owner, "stage": owner, "module_id": owner, "enabled": True, "order": len(agents)}
            installed = module_lookup(owner) if module_lookup else None
            record = owners.get(owner)
            if installed and installed.frontend_root and (not record or record["version"] == installed.version):
                description = installed.describe()
                if description.get("frontend"):
                    item["implementation"] = {"frontend": description["frontend"], "version": installed.version}
                    item["renderer"] = {"dashboard":"module", "report":"module", "fallback":"descriptor"}
            if record and "implementation" not in item:
                item["archive_fallback"] = True
            agents.append(item)
        return {"ok": True, "agents": agents, "read_only": True,
                "presentation": {**saved, "source": "recorded"}}

    @router.get("/api/review/runs")
    def runs():
        items = []
        for path in sorted(root.glob("*/review/index.json"), reverse=True):
            try:
                resolved = safe_child(archive(path.parent.parent.name), "index.json")
                data = read(resolved)
                items.append({"run_id": data["run_id"], "points": len(data["points"])})
            except (ValueError, KeyError, HTTPException):
                continue
            if len(items) >= 200:
                break
        return {"runs": items, "read_only": True}

    @router.get("/api/review/reports")
    def report_runs(response: Response):
        from reporting.research import available_runs
        response.headers["Cache-Control"] = "private, no-store"
        return {"read_only": True, "runs": list(available_runs(root))}

    @router.get("/api/review/{run_id}/report")
    @router.get("/api/review/{run_id}/report.json")
    def report(run_id: str, request: Request):
        from reporting import paper, reproduce, research
        try:
            result = research.build(root, run_id)
        except (ValueError, OSError, RecursionError):
            raise HTTPException(404, "Study not recorded") from None
        headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
                   "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'"}
        if request.url.path.endswith(".json"):
            return Response(reproduce.encode(result), media_type="application/json", headers=headers)
        return Response(paper.render(result, web=True)[0], media_type="text/html", headers=headers)

    @router.get("/api/review/{run_id}/reproduction.zip")
    def reproduction(run_id: str, meshes: bool = False):
        from tempfile import TemporaryFile
        from fastapi.responses import StreamingResponse
        from starlette.background import BackgroundTask
        from reporting.research import export

        archive = TemporaryFile()
        try:
            export(root, run_id, archive, meshes=meshes)
            size = archive.tell()
            archive.seek(0)
        except (OSError, ValueError, RecursionError):
            archive.close()
            raise HTTPException(404, "Study not available") from None
        except Exception:
            archive.close()
            raise
        suffix = "-stl" if meshes else ""
        headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
                   "Content-Length": str(size),
                   "Content-Disposition": f'attachment; filename="AX4LAB-{run_id}{suffix}.zip"'}
        return StreamingResponse(iter(lambda: archive.read(256 * 1024), b""), media_type="application/zip",
                                 headers=headers, background=BackgroundTask(archive.close))

    @router.get("/api/review/{run_id}/outcomes")
    def outcomes(run_id: str, response: Response, cycle: int | None = None):
        from utils.run_outcomes import cycle_outcome
        response.headers["Cache-Control"] = "private, no-store"
        try:
            return cycle_outcome(root, run_id, cycle)
        except (ValueError, OSError, RecursionError):
            raise HTTPException(404, "Cycle not recorded")

    @router.get("/api/review/{run_id}/points")
    def points(run_id: str):
        try:
            return read(safe_child(archive(run_id), "index.json"))
        except ValueError:
            raise HTTPException(404, "Not recorded")

    @router.get("/api/review/{run_id}/points/{point_id}")
    def point(run_id: str, point_id: str):
        if len(point_id) != 6 or not point_id.isdigit():
            raise HTTPException(404, "Not recorded")
        try:
            data = read(safe_child(archive(run_id), f"{point_id}.json"))
            if data.get("run_id") != run_id or data.get("id") != point_id:
                raise ValueError()
            return data
        except ValueError:
            raise HTTPException(404, "Not recorded")

    @router.get("/api/review/{run_id}/assets/{name}")
    def asset(run_id: str, name: str):
        try:
            path = safe_child(safe_child(archive(run_id), "assets"), name)
            if path.suffix not in {".png", ".jpg", ".jpeg", ".webp"} or not path.is_file():
                raise ValueError()
            return FileResponse(path, headers={"Cache-Control": "private, max-age=31536000, immutable",
                                               "X-Content-Type-Options": "nosniff"})
        except ValueError:
            raise HTTPException(404, "Not recorded")

    @router.get("/api/review/{run_id}/artifacts")
    def artifacts(run_id: str):
        from utils.run_review_artifacts import artifact_index
        try:
            return artifact_index(root, run_id, paths=paths)
        except (ValueError, OSError):
            raise HTTPException(404, "Recorded session artifacts unavailable")

    @router.get("/api/review/{run_id}/files/{relative:path}")
    def artifact_file(run_id: str, relative: str, download: bool = False):
        from utils.run_review_artifacts import artifact_media_type, artifact_path
        try:
            if not safe_child(archive(run_id), "index.json").is_file():
                raise ValueError()
            path = artifact_path(root, run_id, relative)
            return FileResponse(path, media_type=artifact_media_type(path), filename=path.name,
                                content_disposition_type="attachment" if download else "inline",
                                headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                         "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'"})
        except (ValueError, OSError):
            raise HTTPException(404, "Recorded artifact unavailable")

    return router
