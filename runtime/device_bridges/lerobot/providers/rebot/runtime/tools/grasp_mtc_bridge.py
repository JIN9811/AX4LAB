"""Bridge current, measured wrist detections to the MTC task runner."""
import json
import math
import time
from concurrent.futures import Future

from grasp_model_pool import BACKENDS

import numpy as np
from scipy.spatial.transform import Rotation
from std_srvs.srv import Trigger

from rebot_vr_mock.grasp_geometry import CAMERA_SERIALS

MAX_CAPTURE_AGE = 120.
MAX_CANDIDATES = 5
MTC_VISION_BACKENDS = ("graspnet", "yolo_obb", "yolo_foundationpose")


def _pose(transform):
    matrix = np.asarray(transform, dtype=float)
    if (matrix.shape != (4, 4) or not np.isfinite(matrix).all()
            or not np.allclose(matrix[3], [0, 0, 0, 1])
            or not np.allclose(matrix[:3, :3].T @ matrix[:3, :3], np.eye(3), atol=1e-4)
            or not np.isclose(np.linalg.det(matrix[:3, :3]), 1, atol=1e-4)):
        raise ValueError("Invalid grasp pose transform")
    return {"position": matrix[:3, 3].tolist(),
            "orientation": Rotation.from_matrix(matrix[:3, :3]).as_quat().tolist()}


def require_stationary_feedback(status):
    if (status.get("recovery", {}).get("busy") or status.get("fault") or status.get("hold_requested")
            or status.get("tracking") != {"left": False, "right": False}):
        raise RuntimeError("Stationary feedback required; finish motion or recovery before detecting")


def candidate_payload(node, side, *, expected_backend=None):
    if (node.busy or getattr(node, 'model_change', None) or node.recovery_required or node.side != side
            or not node.mtc_run_id or not node.candidates):
        raise ValueError(f"No fresh completed detection for {side}; run GraspDetect")
    backend = node.candidate_backend
    if backend not in BACKENDS or (expected_backend is not None and backend != expected_backend):
        raise ValueError("Completed detection backend differs from the requested source")
    node.require_current_surface()
    # Capture already checked the support scene; the consuming planner reads
    # its own scene. Export must not repeat a ROS wait under the service lock.
    if not node.capture_frames:
        raise ValueError("Missing wrist capture")
    captures = [frame["meta"] for frame in node.capture_frames]
    if any(meta["side"] != side or meta["serial"] != CAMERA_SERIALS[side] for meta in captures):
        raise ValueError("Wrist capture differs from selected arm")
    now = time.time()
    timestamps = [float(meta["time"]) for meta in captures]
    if any(not 0 <= now - stamp <= MAX_CAPTURE_AGE for stamp in timestamps):
        raise ValueError("Wrist capture expired; run GraspDetect again")
    status, joints = node.state()
    if expected_backend is not None:
        require_stationary_feedback(status)
    chosen = node.display_candidate
    order = [chosen, *(i for i in range(len(node.candidates)) if i != chosen)]
    candidates = []
    for i in order[:MAX_CANDIDATES]:
        _, grasp, pre, reference = node.candidates[i]
        if not reference or any(k not in joints or not math.isfinite(joints[k] - q)
                                or abs(joints[k] - q) > .02 for k, q in reference.items()):
            raise ValueError("Robot moved since detection; run GraspDetect again")
        candidates.append({"index": i, "grasp": _pose(grasp), "pregrasp": _pose(pre)})
    return {"arm": side, "frame": "world", "backend": backend,
            "run_id": node.mtc_run_id, "captured_at": min(timestamps),
            **candidates[0], "candidates": candidates}


class GraspMtcBridge:
    def prepare_task_models(self, backend):
        """Load missing residents before this accepted task can capture or move."""
        models=self.models.status()['models']
        missing=[name for name in BACKENDS[backend] if models.get(name,{}).get('state')!='ready']
        if not missing:return
        if self.stop_event.is_set():raise RuntimeError('Canceled')
        self.phase='MODEL_LOADING'
        self.detail=f"Loading required models: {', '.join(missing)}"
        transfer=getattr(self,'mtc_transfer',None)
        if transfer and transfer.get('busy'):
            transfer.update(phase=self.phase,detail=self.detail)
        self.publish()
        for name in missing:
            if self.stop_event.is_set():raise RuntimeError('Canceled')
            # ModelPool serializes loading and reuses any already-live worker.
            self.models.load(name)
        if self.stop_event.is_set():raise RuntimeError('Canceled')
        self.log('MODELS_READY',backend=backend,loaded=missing)

    def init_grasp_services(self, group):
        def register(name, callback):
            def invoke(_req, res):
                try:
                    res.message = json.dumps(callback(), allow_nan=False)
                    res.success = True
                except Exception as exc:
                    res.success, res.message = False, str(exc)
                return res
            self.search_services.append(self.create_service(
                Trigger, "/grasp_search/" + name, invoke, callback_group=group))

        for op in ("load", "unload", "status"):
            register(f"models/{op}", lambda op=op: self.control_models(op))
        for model in self.models.commands:
            for op in ("load", "unload"):
                register(f"models/{model}/{op}", lambda op=op, model=model: self.control_models(op, model))
        for backend in BACKENDS:
            register(f"models/backend/{backend}", lambda backend=backend: self.control_models("backend", backend))
        for side in ("left", "right"):
            register(f"{side}/mtc_detect", lambda side=side: self.detect_for_mtc(side))
            register(f"{side}/mtc_candidate", lambda side=side: self.candidate_for_mtc(side))
            for backend in MTC_VISION_BACKENDS:
                register(f"{side}/mtc_detect/{backend}",
                         lambda side=side, backend=backend: self.detect_for_mtc(side, backend))

    def control_models(self, op, target=None):
        if op == "status":
            return self.models.status()
        operation = (op, target)
        with self.lock:
            pending = self.model_change
            if ((self.busy and not pending) or (op != 'load' and getattr(self, "recovery_required", False))
                    or getattr(self, "recovery_attempt_id", None) or getattr(self, "route_lease_token", None)
                    or getattr(self, "route_cleanup_token", None) or (pending and pending[0] != operation)):
                raise RuntimeError("Search or model operation in progress")
            if not pending:
                done = Future()
                self.model_change = (operation, done)
                self.busy = True
        if pending:
            # Duplicate calls share the acknowledgement, including failures.
            return pending[1].result(timeout=300)
        try:
            if op == "load":
                self.models.load(target)
            elif op == "unload":
                self.models.unload(target)
                candidate_models = BACKENDS.get(getattr(self, "candidate_backend", None), ())
                if target is None or target in BACKENDS[self.models.backend] or target in candidate_models:
                    with self.lock:
                        self.mtc_run_id = None
            elif op == "backend":
                if self.a.grasp_backend != target:
                    self.check_model_attachment()
                    with self.lock:
                        self.models.select_backend(target)
                        self.a.grasp_backend = target
                        self.gate.clear()
                        self.reports = []
                        self.capture_frames = []
                        self.cloud_source = None
                        self._pending_legacy_cloud = False
                        if hasattr(self.a,'output'):
                            (self.a.output/'visualization-cloud.npz').unlink(missing_ok=True)
                        self.scene_points = []
                        self.scene_colors = []
                        self.scene_target = []
                        self.preview_paths = []
                        self.inference_reference = None
                        self.specimen_model = self.multiview_result = self.fused = None
                        self.multiview_candidates = []
                        self.pick_cad_object = self.pick_object = None
                        self.clear_candidates()
                        self.phase = "IDLE"
                        self.detail = f"Selected {target}; capture again for new grasp candidates."
            else:
                raise ValueError(f"Unknown model operation: {op}")
            status = self.models.status()
            done.set_result(status)
            return status
        except BaseException as exc:
            done.set_exception(exc)
            raise
        finally:
            with self.lock:
                self.model_change = None
                self.busy = False

    def candidate_for_mtc(self, side):
        with self.lock:
            if getattr(self, "mtc_plan_only", False):
                raise ValueError("Latest detection belongs to the standalone MTC plan; run GraspDetect again")
            return candidate_payload(self, side)

    def detect_for_mtc(self, side, backend=None):
        # Bind the result to this invocation even if another caller recaptures.
        with self.lock:
            options = {} if backend is None else {"backend": backend}
            accepted, reason = self.command("mtc_capture", side=side, **options)
            if not accepted:
                raise RuntimeError(reason)
            worker = self.worker
        worker.join(timeout=230)
        with self.lock:
            if worker.is_alive():
                raise TimeoutError("Capture/inference still running; inspect grasp search status")
            if self.worker is not worker:
                raise RuntimeError("Capture was superseded")
            if self.phase != "FOUND":
                raise RuntimeError(self.detail)
            return candidate_payload(self, side, expected_backend=backend)
