"""Bounded object localization policy, independent of ROS and motors."""
import math

CAPABILITIES = {'schema_version': '1.0', 'tasks': ['update_object_pose'],
                'objects': {'scale_01': {'detector': 'blue_fascia_metric_pan_v1',
                                         'pose_estimator':'fused_cloud_model_icp_v1',
                                         'placement_calibrated': False}},
                'arms': ['left', 'right'], 'max_views': 3,
                'mapping': 'measured_FK_nominal_extrinsics', 'slam': False}


def validate_request(data):
    if not isinstance(data, dict) or set(data) - {'task', 'object_id', 'mode', 'views'}:
        raise ValueError('Expected task, object_id, optional mode/views only')
    if data.get('task') != 'update_object_pose':
        raise ValueError('Unsupported task')
    if data.get('object_id') not in CAPABILITIES['objects']:
        raise ValueError('Unsupported object: model and detector must be registered first')
    result = dict(data, mode=data.get('mode', 'execute'), views=data.get('views', 2))
    if result['mode'] not in ('execute', 'plan_only'):
        raise ValueError('mode must be execute or plan_only')
    if type(result['views']) is not int or not 1 <= result['views'] <= 3:
        raise ValueError('views must be an integer from 1 to 3')
    return result


def run_localization(backend, request):
    """Backend owns measured state, cancellation and exclusive execution.

    Plan misses and perception misses may fall back. Execution exceptions never
    fall back: physical state must be investigated before moving another arm.
    Like specimen search, take the first feasible candidate for each view.
    The backend orders arms cheaply; do not plan every arm/view to score them.
    Every move is still freshly planned by the existing execution backend.
    """
    observations = []
    planned = []
    completed_views = set()
    for candidate in backend.candidates():
        backend.check()
        if candidate['view'] in completed_views:
            continue
        plan = backend.plan(candidate)
        if plan is None:
            continue
        if not math.isfinite(plan['cost']) or plan['cost'] < 0:
            raise ValueError('Invalid planner cost')
        if request['mode'] == 'plan_only':
            planned.append(plan)
            completed_views.add(candidate['view'])
            continue
        backend.event('selected', candidate=candidate, cost=plan['cost'])
        backend.check()
        backend.execute(plan)
        backend.check()
        observation = backend.observe(candidate)
        if observation is None:
            backend.event('perception_miss', candidate=candidate)
            continue
        observations.append(observation)
        completed_views.add(candidate['view'])
        if len(observations) >= request['views']:
            backend.check()
            return backend.commit(observations)
    if request['mode'] == 'plan_only':
        return {'status': 'planned' if planned else 'unreachable',
                'updated': False, 'candidates': planned}
    raise RuntimeError('Insufficient reliable observations; previous object pose retained')
