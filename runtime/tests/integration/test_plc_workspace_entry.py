"""Main GUI entry checks for the PLC device workspace."""

from fastapi.testclient import TestClient

from app.main import app


def test_main_gui_exposes_working_plc_device_workspace_entry() -> None:
    client = TestClient(app)

    dashboard = client.get("/")
    workspace = client.get("/plc")

    assert dashboard.status_code == 200
    # The printer tabs are a nested section before the device grid.
    grid = dashboard.text.split("<h2>Device Workspaces</h2>", 1)[1].split('class="workspace-grid"', 1)[1]
    links = grid.split("</section>", 1)[0].split("</a>")
    plc = next(link for link in links if 'id="btn-open-plc"' in link)
    assert 'href="/plc"' in plc
    assert "PLC Safety" in plc
    assert "PLC Safety Bridge" in workspace.text
    assert workspace.status_code == 200
    assert 'id="plc-workspace"' in workspace.text
