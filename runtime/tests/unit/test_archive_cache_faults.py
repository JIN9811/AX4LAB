"""Optional cached input must not alter the evidence on a cache fault."""
import json
from types import SimpleNamespace

import pytest

from orchestrator.state import OrchestratorState
from utils import agent_artifact_archive as archive


@pytest.mark.asyncio
async def test_optional_checkpoint_cache_does_not_call_legacy_properties(tmp_path):
    class Legacy:
        artifact_run_root = tmp_path / "runs"
        paths = None
        lookups = 0

        @property
        def _archive_checkpoints(self):
            self.lookups += 1
            raise RuntimeError("optional property must not be invoked")

    class Producer:
        name = "design_agent"

        @archive.archive_agent_run
        async def run(self, state, ctx):
            return SimpleNamespace(success=True, summary="done", data={})

    owner = Legacy()
    state = OrchestratorState(run_id="cache-fixture", experiment_id="fixture")
    expected = archive._public(state.model_dump(mode="json"))
    result = await Producer().run(state, owner)
    assert result.success
    assert owner.lookups == 0
    file = tmp_path / "runs" / state.run_id / result.data["artifact_execution"]["manifest_path"]
    assert json.loads(file.with_name("input.json").read_bytes())["state"] == expected


def test_unrelated_well_formed_compressed_cache_rows_are_rebuilt(tmp_path):
    cache = {}
    payload = {"state": {"run_id": "test", "run_metadata": {"orchestrator_checkpoints": {
        "a": {"status": "consumed", "payload": {"mark": "alpha"}},
        "b": {"status": "consumed", "payload": {"mark": "beta"}},
    }}}}
    target = tmp_path / "input.json"
    archive._json(target, payload, checkpoint_cache=cache)
    original = target.read_bytes()
    rows = cache["rows"]
    a, b = rows
    rows[a], rows[b] = rows[b], rows[a]
    archive._json(target, payload, checkpoint_cache=cache)
    assert target.read_bytes() == original
