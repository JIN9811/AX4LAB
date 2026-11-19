import numpy as np
import pytest


def test_disabled_join_is_exact_legacy_union_and_rounding_is_local():
    from workspaces.design.providers.airless_junctions import join_fields
    a=np.array([0., -3., 2., 10.])
    b=np.array([0., 2., -3., 10.])
    assert np.array_equal(join_fields(a,b,0),np.minimum(a,b))
    actual=join_fields(a,b,2)
    assert np.allclose(actual,[-.5,-3.,-3.,9.5])
    assert np.all(actual<=np.minimum(a,b))


@pytest.mark.parametrize('width',[-1,float('nan'),float('inf')])
def test_invalid_join_width_is_rejected(width):
    from workspaces.design.providers.airless_junctions import join_fields
    with pytest.raises(ValueError):
        join_fields(np.array([0.]),np.array([0.]),width)
