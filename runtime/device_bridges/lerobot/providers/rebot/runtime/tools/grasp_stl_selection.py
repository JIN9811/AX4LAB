"""Persist the operator's specimen mesh and prepare it for all FoundationPose captures."""
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import sys
import threading

from rcl_interfaces.msg import ParameterType
from rcl_interfaces.srv import SetParametersAtomically

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'console'))
from rebot_tasks.stl_library import StlLibrary
from rebot_tasks.store import Conflict, atomic_json


class GraspStlSelection:
    def init_stl_library(self, args):
        self.stls = StlLibrary(args.stl_library)
        config_path = args.foundation_config.resolve()
        self.foundation_base = json.loads(config_path.read_text())
        catalog = self.stls.list()
        if catalog['active_id'] is None:
            source = (config_path.parent / Path(self.foundation_base['mesh']).expanduser()).resolve()
            data = source.read_bytes()
            if hashlib.sha256(data).hexdigest() != self.foundation_base['mesh_sha256']:
                raise ValueError('Initial specimen STL does not match the FoundationPose configuration')
            active = self.stls.seed(source.name, data, self.foundation_base['mesh_scale_to_m'])
        else:
            active = next(item for item in catalog['items'] if item['id'] == catalog['active_id'])
        self.active_stl = active
        args.foundation_config = self.stl_config(args.output, active)

    def stl_config(self, output, item):
        config = {**self.foundation_base,
                  'mesh': str(self.stls.mesh_path(item['id']).resolve()),
                  'mesh_sha256': item['sha256'], 'mesh_scale_to_m': item['scale_to_m'],
                  'stl_id': item['id'], 'stl_name': item['name']}
        digest = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
        path = output / 'stl-configs' / (digest + '.json')
        atomic_json(path, config)
        return path

    def register_stl_service(self, group):
        def apply(request, response):
            try:
                params = request.parameters
                if (len(params) != 1 or params[0].name != 'stl_id'
                        or params[0].value.type != ParameterType.PARAMETER_STRING):
                    raise ValueError('Expected one string parameter named stl_id')
                result = self.apply_stl(params[0].value.string_value)
                response.result.successful = True
            except Exception as exc:
                response.result.successful = False
                code = (409 if isinstance(exc, Conflict) else 404 if isinstance(exc, FileNotFoundError)
                        else 400 if isinstance(exc, ValueError) else 503)
                result = {'error': str(exc), 'code': code}
            response.result.reason = json.dumps(result, allow_nan=False)
            return response
        self.search_services.append(self.create_service(
            SetParametersAtomically, '/grasp_search/stls/apply', apply, callback_group=group))

    def apply_stl(self, ident):
        with self.lock:
            if (self.busy or self.model_change or self.recovery_required or self.route_lease_token
                    or self.route_cleanup_token or getattr(self, "recovery_attempt_id", None)):
                raise Conflict('Finish the current search, recovery or model operation before changing STL')
            self.busy = True
            self.model_change = ('stl', threading.Event())
        try:
            with ExitStack() as prepared:
                with self.stls.applying(ident) as item:
                    if self.active_stl['id'] == item['id']:
                        return {'active_id': ident, 'item': item}
                    self.check_model_attachment()
                    config = self.stl_config(self.a.output, item)
                    prepared.enter_context(self.models.prepare_foundation_config(config))
                # The catalog now points at the prepared geometry. The pool swaps
                # workers on exit. A failed catalog write discards the replacement.
            with self.lock:
                self.a.foundation_config = config
                self.active_stl = item
                self.mtc_run_id = None
                self.capture_frames = []
                self.specimen_model = self.multiview_result = self.fused = None
                self.multiview_candidates = []
                self.pick_cad_object = self.pick_object = None
                if self.held_cad is not None:
                    self.held_cad = None
                    self.save_held_cad()
                self.clear_candidates()
            return {'active_id': ident, 'item': item}
        finally:
            with self.lock:
                self.model_change[1].set()
                self.model_change = None
                self.busy = False

    def check_model_attachment(self):
        # A cached observation can outlive the actual planning scene.
        if not self.pick_scene.service_is_ready():
            if self.held_cad is not None or self.attached_visual is not None:
                raise Conflict('Current specimen attachment cannot be verified')
            return

        from moveit_msgs.srv import GetPlanningScene
        from moveit_msgs.msg import PlanningSceneComponents
        from rebot_vr_mock.gripper_assets import payload_attachments
        request = GetPlanningScene.Request()
        request.components.components = PlanningSceneComponents.ROBOT_STATE_ATTACHED_OBJECTS
        result = self.await_future(self.pick_scene.call_async(request), 5, ignore_stop=True)
        if payload_attachments(result.scene.robot_state):
            raise Conflict('Release the attached specimen before changing its perception settings')
