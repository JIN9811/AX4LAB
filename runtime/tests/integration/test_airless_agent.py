"""Same installed generator through ordinary inputs and the real Design graph."""
from pathlib import Path
import pytest
from workspaces.design.agent_inputs import resolve_agent_inputs
from workspaces.design.catalog import DesignCatalog
from workspaces.design.engine import normalize_request
from agents.design.module import DESIGN_MODULE
from tests.integration.test_design_workspace_agent import context, state_for


@pytest.mark.asyncio
@pytest.mark.parametrize('family', ['straight', 'crossed', 'reentrant', 'tpms_primitive', 'tpms_gyroid'])
async def test_real_design_agent_uses_annular_request_without_gyroid_fields(context, family):
    value = {'module_id':'airless_tire_designer', 'geometry_id':'airless_'+family, 'provider_version':'1.0.0'}
    ordinary = resolve_agent_inputs({'geometry_type':'airless_'+family}, memory_root=context.paths.memory_root)
    assert ordinary['geometry_request'] == normalize_request(value, DesignCatalog())
    state = state_for(value, manufacturing_constraints={'max_specimen_size_mm':[160,160,30], 'utm_fixture_limit_mm':[160,160,30]})
    result = await DESIGN_MODULE.factory().run(state, context)
    assert result.success, result
    spec = result.data['experiment_spec']
    assert spec['specimen_size_mm'] == [142.,142.,28.]
    assert spec['geometry_type'] == 'airless_'+family
    assert 'cell_size_mm' not in spec and 'wall_thickness_mm' not in spec
    assert Path(spec['geometry_result']['stl_path']).is_file()
    assert spec['design_evaluation']['validity']['status'] == 'pass'
    assert result.data['handoff_packet']['status'] == 'ready'
    assert [name for name, _ in context.tools.calls] == ['geometry.generate_metamaterial_stl']


@pytest.mark.asyncio
async def test_existing_fixture_limits_are_not_relaxed_for_tire(context):
    with pytest.raises(ValueError, match='envelope'):
        await DESIGN_MODULE.factory().run(state_for({'module_id':'airless_tire_designer',
            'geometry_id':'airless_straight','provider_version':'1.0.0'}), context)
