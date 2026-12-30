"""Bind a wrist search to one registered support in the D555 workcell."""
import json
import math
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SURFACE_LABELS = {
    'table': 'Table', 'utm_platen': 'UTM lower platen', 'scale_pan': 'Scale pan',
    'printer_left': 'Left printer bed', 'printer_right': 'Right printer bed',
    'manual': 'Manual table ROI',
}
SURFACE_OPERATIONS = {
    'preview', 'start', 'scan', 'capture', 'mtc_capture', 'pick', 'pick_plan',
    'pick_place', 'pick_place_plan', 'mtc_observe_plan', 'graspnet_mtc_plan', 'graspnet_mtc_pick',
    'mtc_transfer_plan', 'mtc_transfer_run',
}


def check_surface_work(node, *, poll=False):
    if not getattr(node, 'guard_surface', False):
        return
    # State polling also runs inside motion monitoring. Keep its steady-state
    # disk reads bounded, but force a fresh sample at explicit action boundaries.
    now = time.monotonic()
    if poll and now - getattr(node, '_last_surface_check', 0.) < .2:
        return
    node.require_current_surface()
    node._last_surface_check = now


def support_region(name, support):
    from rebot_vr_mock.grasp_search import Region
    pose = support.pose
    # Region/MoveIt and the registered support use horizontal working surfaces.
    if abs(float(pose[2, 2]) - 1.) > 1e-6:
        raise ValueError(f'{name} support is tilted')
    return Region(float(pose[0,3]), float(pose[1,3]), math.atan2(pose[1,0], pose[0,0]),
                  float(support.size[0]), surface=name, z=float(pose[2,3]),
                  depth=float(support.size[1]), circle=support.circle,
                  ceiling=support.clearance_m if name == 'utm_platen' else None)


class SurfaceSelection:
    def init_surface_selection(self):
        from rebot_vr_mock.grasp_search import Region
        self.manual_region = self.region if self.region.surface is None else Region()
        self.surface_revision = None
        self.surface_error = None
        self.guard_surface = False
        self._surface_dirty = False
        output = getattr(getattr(self, 'a', None), 'output', None)
        if output is None:
            return
        preference = output / 'search-surface.json'
        if preference.is_file() and (self.a.use_saved_surface or self.region.surface):
            saved = json.loads(preference.read_text())
            self.manual_region = Region(**saved['manual_region'])
            if self.a.use_saved_surface:
                self.region = Region(**saved['region'])
        if self.region.surface:
            try:
                self.region, self.surface_revision = self.read_search_surface(self.region.surface)
            except (RuntimeError, ValueError, OSError) as exc:
                # Keep the last outline available for RViz's selection menu.
                # All consumers must resolve this support again before planning.
                self.surface_error = str(exc)
                self.phase, self.detail = 'SURFACE_UNAVAILABLE', str(exc)

    def persist_search_surface(self, region):
        output = getattr(getattr(self, 'a', None), 'output', None)
        if output is None:
            return
        preference = output / 'search-surface.json'
        manual = self.manual_region if region.surface else region
        temporary = preference.with_suffix('.tmp')
        temporary.write_text(json.dumps(dict(region=region.dump(), manual_region=manual.dump()), indent=2))
        temporary.replace(preference)

    def available_surfaces(self, *, allow_retained_utm=True):
        from grasp_search_surfaces import PRINTERS, Surface, load_surfaces
        surfaces = load_surfaces(ROOT, allow_retained_utm=allow_retained_utm)
        # The tracker can temporarily lose the bed behind a moving arm.
        # Resolve the same applied collision geometry as a printer pickup.
        # Keep the tracker itself independent so it can still report occlusion.
        for name in PRINTERS:
            if name in surfaces:
                continue
            from printer_wrist_bed import _checked_layout, _printer, BED_SIZE, BED_CENTER_Y
            from grasp_search_surfaces import offset
            try:
                layout = _checked_layout(ROOT, name)
                body, height = _printer(layout, name)
            except (ValueError, RuntimeError, OSError):
                continue
            surfaces[name] = Surface(offset(body, [0., BED_CENTER_Y, height]),
                                     (BED_SIZE, BED_SIZE), revision=layout['revision'])
        return surfaces

    def read_search_surface(self, name):
        view = getattr(self, 'printer_planning_view', None)
        if view is not None and name == view.printer:
            # D405 measured and applied this bed for the active route. A
            # pending overhead fit is not an applied scene change.
            view.require_current_surface()
            return view.region, view.revision
        # Resolve the same last applied platen before dispatch, during a
        # connected solve and on handoff, even between serial samples.
        available = self.available_surfaces()
        support = available.get(name)
        if support is None:
            raise RuntimeError(f'{name} unavailable in the current workcell')
        return support_region(name, support), support.revision

    def invalidate_surface_results(self):
        self.gate.clear()
        self.reports = []
        self.preview_paths = []
        self.capture_frames = []
        self.multiview_candidates = []
        self.multiview_result = self.fused = self.specimen_model = None
        self.clear_candidates()
        if getattr(self, 'scene_has_payload', None) is False and self.attached_visual is None:
            with self.publish_lock:
                self.scene_points, self.scene_colors, self.scene_target = [], [], []
                self.cloud_source = self.specimen_world = None
                self._pending_legacy_cloud = False
                (self.a.output / 'visualization-cloud.npz').unlink(missing_ok=True)
        if hasattr(self, 'paths'):
            from moveit_msgs.msg import DisplayTrajectory
            self.paths.publish(DisplayTrajectory(model_id='dual_rebot_rs'))

    def set_search_surface(self, name):
        with self.lock:
            if self.busy or getattr(self, 'route_cleanup_token', None) or getattr(self, 'recovery_attempt_id', None):
                raise RuntimeError('Search worker busy')
            if name not in SURFACE_LABELS:
                raise ValueError(f'Unknown search surface {name}')
            if self.region.surface is None:
                self.manual_region = self.region
            region, revision = ((self.manual_region, None) if name == 'manual'
                                else self.read_search_surface(name))
            self.persist_search_surface(region)
            if region != self.region or revision != self.surface_revision or self.surface_error:
                self.region, self.surface_revision, self.surface_error = region, revision, None
                self.invalidate_surface_results()
                self._surface_dirty = False
                self.draw_region()
                if not self.recovery_required:
                    self.phase, self.detail = 'EDITED', f'{SURFACE_LABELS[name]} selected. Preview or capture again.'
            self.publish()
            return f'Selected {name}'

    def require_current_surface(self):
        """Check active capture/plan against a new workcell snapshot before use."""
        with self.lock:
            if self.region.surface is None:
                return
            if self.surface_error:
                raise RuntimeError(self.surface_error)
            try:
                region, revision = self.read_search_surface(self.region.surface)
                if region != self.region or revision != self.surface_revision:
                    raise RuntimeError(f'{self.region.surface} changed. Preview or capture again.')
            except (RuntimeError, ValueError, OSError) as exc:
                if self.busy and self.guard_surface:
                    self._surface_dirty = True
                    self.surface_error = str(exc)
                raise

    def refresh_search_surface(self):
        with self.lock:
            name = self.region.surface
            if name is None:
                return
            if self.busy:
                if self.guard_surface and not self.surface_error:
                    try:
                        self.require_current_surface()
                    except (RuntimeError, ValueError, OSError) as exc:
                        self.surface_error = str(exc)
                return
            try:
                region, revision = self.read_search_surface(name)
                error = None
            except (RuntimeError, ValueError, OSError) as exc:
                region, revision, error = self.region, self.surface_revision, str(exc)
            if not self._surface_dirty and (region, revision, error) == (self.region, self.surface_revision, self.surface_error):
                return
            self.region, self.surface_revision, self.surface_error = region, revision, error
            self._surface_dirty = False
            self.invalidate_surface_results()
            self.draw_region()
            if not self.recovery_required:
                self.phase = 'SURFACE_UNAVAILABLE' if error else 'EDITED'
                self.detail = error or f'{name} changed. Preview or capture again.'

    def register_surface_services(self, group):
        from std_srvs.srv import Trigger
        for name in [*SURFACE_LABELS, 'list']:
            def respond(_req, res, name=name):
                try:
                    if name == 'list':
                        with self.lock:
                            available = self.available_surfaces()
                            res.message = json.dumps(dict(selected=self.region.surface or 'manual',
                                available=[key for key in SURFACE_LABELS if key == 'manual' or key in available]))
                    else:
                        res.message = self.set_search_surface(name)
                    res.success = True
                except (ValueError, RuntimeError, OSError) as exc:
                    res.success, res.message = False, str(exc)
                return res
            self.search_services.append(self.create_service(Trigger, '/grasp_search/surfaces/' + name,
                                                            respond, callback_group=group))

    def search_surface_menu(self, feedback, name):
        try:
            self.set_search_surface(name)
        except (RuntimeError, ValueError, OSError) as exc:
            self.get_logger().warning(str(exc))
            with self.lock:
                if not self.busy and not self.recovery_required:
                    self.detail = str(exc)
