"""Recognition must not mistake a dispatched pickup or unknown result for a return."""
import json
import pytest
from rebot_tasks.return_review import _trace


def trace(side):
    surface = 'printer_' + side
    reason = 'MTC planning failed: rejected approach'
    detail = f'Printer pickup unavailable: {side}: {reason}'
    rows = [dict(event='START',operation='mtc_transfer_run',region=dict(surface=surface))]
    rows.extend(dict(event=event) for event in (
        'PICK_PLANNER_PRELOAD_START','PICK_PLANNER_PRELOAD','TABLE_REGISTRATION','CAPTURE_READY',
        'SPECIMEN_COLLISION','MTC_PRINTER_IK_SCREENED','MTC_PLACEMENT_GEOMETRY_SCREENED',
        'MTC_NATIVE_PLAN_TIMING','MTC_NATIVE_PLAN_TIMING','MTC_WEIGH_GOALS_RANKED'))
    rows.extend([dict(event='MTC_GRASP_PLACEMENT_REJECTED',reason='UTM approach'),
                 dict(event='MTC_PRINTER_ARM_REJECTED',printer=surface,side=side,reason=reason),
                 dict(event='PICK_EXECUTION',status=4,code=1,moveit_code=1),
                 dict(event='ERROR',message=detail),dict(event='FINISH',phase='FAILED',detail=detail)])
    return rows,detail


@pytest.mark.parametrize('side',['left','right'])
def test_verified_empty_return_trace(side):
    rows,detail = trace(side)
    def check(items):
        doc = '\n'.join(json.dumps(dict(r,timestamp=i)) for i,r in enumerate(items,1))
        return _trace(doc,side,detail,0,100)
    assert check(rows)
    assert not check(rows[:-1])
    assert not check(rows[:-3]+rows[-2:])
    assert not check(rows[:-3]+[dict(event='MTC_PRINTER_PICK_PLANNED')]+rows[-3:])
    rows[-3]["status"] = 6
    assert not check(rows)
