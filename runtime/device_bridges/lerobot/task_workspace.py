"""Serve the existing task frontend behind a declared workspace endpoint."""
import json
from pathlib import Path
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

router = APIRouter()
DIST = Path(__file__).parent / 'providers/rebot/runtime/console/web/dist'

@router.get('/manipulation/tasks', include_in_schema=False)
async def task_workspace_redirect(request: Request):
    return RedirectResponse('/manipulation/tasks/' + ('?' + request.url.query if request.url.query else ''))

@router.get('/manipulation/tasks/', response_class=HTMLResponse)
async def task_workspace():
    index = DIST / 'index.html'
    if not index.is_file():
        raise HTTPException(503, 'Task UI build unavailable. Build the installed Rebot task frontend.')
    bootstrap = json.dumps({'apiBase':'/api/manipulation','managedSession':True,
                            'skillsWorkspace':'/lerobot#physical-skills-tab'})
    html = index.read_text().replace('<head>', '<head><script>globalThis.__REBOT_CONSOLE__=' + bootstrap + ';</script>', 1)
    return HTMLResponse(html, headers={'Cache-Control':'no-store'})

@router.get('/manipulation/tasks/{asset:path}', include_in_schema=False)
async def task_asset(asset: str):
    root = DIST.resolve()
    path = (root / asset).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(404, 'Unknown task frontend asset')
    return FileResponse(path)
