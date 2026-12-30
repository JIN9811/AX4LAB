"""Small-stroke Cartesian admittance on a preplanned arm grid. SI force, mm travel."""
from collections import deque
from functools import lru_cache
from pathlib import Path
import math
import numpy as np


@lru_cache(maxsize=2)
def _joint_speeds(side):
    from rebot_vr_mock.moveit_config import load_moveit_config
    config = Path(__file__).resolve().parents[1]/'src/rebot_vr_mock/config/seeed'
    limits = load_moveit_config(config)['robot_description_planning']['joint_limits']
    return np.array([limits[f'{side}_joint{i}']['max_velocity'] for i in range(1,7)])


def search_travel(p):
    return p['travel_mm'] + p.get('tracking_mm', 0.)


def command_travel(p):
    """Plan the whole checked grid, including commands reserved for loaded contact."""
    return search_travel(p) + p.get('press_mm', 0.) + p.get('displacement_mm', 0.)


def contact_rates(p, grid, grid_travel_mm=None):
    """Compile a node's MoveIt velocity factor into the force servo's linear rates."""
    if 'velocity' not in p:
        return p
    from rebot_tasks.contact import LIMITS, PROBE, STROKE, validate_contact
    vmax = _joint_speeds(p['arm'])
    q = np.asarray(grid, dtype=float)

    def slope(axis, distance):
        # Bilinear interpolation makes each partial derivative a convex
        # combination of neighbouring edge slopes, in rad/mm.
        return np.max(np.abs(np.diff(q,axis=axis)),axis=(0,1)) * (q.shape[axis]-1) / distance

    normal = slope(1, command_travel(p) if grid_travel_mm is None else grid_travel_mm)
    seek = LIMITS['seek_mm_s'][1]
    demand = normal * seek
    stroke = 'stroke_mm' in p
    if stroke:
        sweep = LIMITS['speed_mm_s'][1]
        # The levelling loop can unload as fast as the tangent moves.
        relief = sweep if p.get('level_sweep') else seek
        demand = normal * relief + slope(0, p['stroke_mm']) * sweep
    rates = p.copy()
    scale = rates.pop('velocity') / max(1., float(np.max(demand / vmax)))
    rates['seek_mm_s'] = seek * scale
    if stroke:
        rates['speed_mm_s'] = sweep * scale
    return validate_contact(STROKE if stroke else PROBE, rates)


def direct_retreat(p):
    return p.get('direct_retreat', False) and p['frame'].startswith('printer_') and 'stroke_mm' in p


def force_projection(jacobian, normal):
    """Least squares normal force from signed actuator effort, excluding gravity."""
    j = np.asarray(jacobian, float)
    if j.shape != (3, 6) or not np.isfinite(j).all():
        raise ValueError('Invalid contact Jacobian')
    result = np.linalg.lstsq(j, normal, rcond=1.e-4)[0]
    if np.linalg.norm(j @ result - normal) > .02 or np.linalg.norm(result) > 100:
        raise ValueError('Contact normal is not observable at this pose')
    return result


class ContactLoop:
    def __init__(self, params, grid, projection, depth_rows=None, jaw_rows=None, leveling=None):
        self.q = np.asarray(grid, float)
        self.project = np.asarray(projection, float)
        self.depth_rows = None if depth_rows is None else np.asarray(depth_rows, float)
        self.actual_depth = self.level = None
        if self.depth_rows is not None and (
                self.depth_rows.shape != self.q.shape or not np.isfinite(self.depth_rows).all()):
            raise ValueError('Invalid fingertip depth Jacobian')
        self.jaw_rows = None if jaw_rows is None else np.asarray(jaw_rows, float)
        if self.jaw_rows is not None and (self.jaw_rows.shape != self.q.shape or
                                          not np.isfinite(self.jaw_rows).all()):
            raise ValueError('Invalid finger depth difference')
        self.trim_grid = None
        self.trim = self.jaw_bias = 0.
        self.floating = False
        self.float_peak = 0.
        self.approach_rate = 0.
        self.jaw_gap = self.touchdown_gap = None
        if leveling:
            delta = np.asarray(leveling['delta'], float)
            self.jaw_bias = float(leveling['bias_mm'])
            if (self.jaw_rows is None or self.depth_rows is None or delta.shape != self.q.shape
                    or not np.isfinite(delta).all() or not math.isfinite(self.jaw_bias)
                    or np.max(abs(delta)) > .020001 or np.any(delta[:,[0,-1]])):
                raise ValueError('Invalid fingertip leveling grid')
            self.trim_grid = delta
        self.endpoint = params['travel_mm']
        self.press_endpoint = self.endpoint
        self.max_press_command = self.max_press_measured = 0.
        self.search_limit = search_travel(params)
        self.press_mm = params.get('press_mm', 0.)
        self.press_during_pull = params.get('press_during_pull', False)
        self.displacement = params.get('displacement_mm')
        self.target_n = None if self.press_during_pull or self.displacement else params.get('target_n')
        self.command_limit = self.search_limit
        if self.press_mm and depth_rows is None:
            raise ValueError('Post-contact travel requires measured edge depth')
        self.travel, self.length = command_travel(params), params.get('stroke_mm', 0.)
        if self.displacement:
            self.command_limit = self.travel
        self.clearance = None
        if leveling and 'grid_travel_mm' in leveling:
            checked = leveling['grid_travel_mm']
            if not self.search_limit <= checked <= self.travel:
                raise ValueError('Invalid checked contact travel')
            self.travel = checked
            if 'checked_depths_mm' in leveling:
                depth = np.asarray(leveling['checked_depths_mm'],float)
                if (depth.shape!=(len(self.q),) or not np.all(np.isfinite(depth))
                        or np.any(depth<self.search_limit) or np.any(depth>checked)):
                    raise ValueError('Invalid local contact travel')
                # Each interval uses both endpoint rows. Blend the neighbouring
                # interval minima so crossing a row cannot step the wrist.
                self.clearance = np.minimum.reduce([depth, np.r_[depth[0],depth[:-1]],
                                                    np.r_[depth[1:],depth[-1]]])
        self.max_measured = None
        if (self.q.ndim != 3 or self.q.shape[2] != 6 or self.q.shape[1] < 2
                or self.q.shape[0] < (2 if self.length else 1)
                or self.project.shape != self.q.shape or not np.isfinite(self.q).all()
                or not np.isfinite(self.project).all() or np.max(np.abs(self.project)) > 100
                or any(np.max(np.abs(np.diff(self.q,axis=i)),initial=0.) > .09 for i in (0,1))):
            raise ValueError('Invalid or discontinuous contact grid')
        self.velocity = params.get('velocity')
        self.p = contact_rates(params,self.q,self.travel)
        self.require_touchdown = 'touchdown_mm_s' in params
        self.seek_rate = min(self.p['seek_mm_s'], params.get('touchdown_mm_s', self.p['seek_mm_s']))
        self.slow_at = (max(0., min(self.endpoint, self.endpoint + params['z_offset_mm'] - 2.))
                        if params.get('tracking_mm') else 0.)
        # The fixed housing edge starts its contact search 1 mm above the
        # taught plane. Keep the checked hover for entry, lift and retreat.
        self.search_start = None
        self.body_probe = params.get('contact_surface') == 'body_edge' and not self.length
        if self.body_probe:
            if self.depth_rows is None:
                raise ValueError('Missing gripper edge height feedback')
            self.slow_at = 0.
        elif params.get('contact_surface') == 'body_edge' and params.get('tracking_mm'):
            if self.depth_rows is None:
                raise ValueError('Missing gripper edge height feedback')
            self.search_start = max(0., min(self.endpoint, self.endpoint + params['z_offset_mm'] - 1.))
            self.slow_at = self.search_start
        self.touch_depth = None
        self.seek_limit_at = None
        self.skipped = False
        self.phase, self.reason = 'tare', ''
        self.last, self.start = None, None
        self.previous_sag = None
        self.last_advance = 0.
        self.zeros, self.count = deque(maxlen=8), 0
        self.force = self.depth = self.offset = 0.
        self.swept = self.peak_force = 0.
        self.pull_start_n = self.pull_start_mm = None
        self.finish_sweep = bool(self.length and params.get('finish_sweep'))
        self.contact_mm = None
        self.press_start = None
        self.bed_run = None
        self.on_bed_mm = self.loaded_mm = self.force_distance = 0.
        if self.length and self.depth_rows is not None and params['frame'].startswith('printer_'):
            from grasp_search_surfaces import BED_SIZE
            # Stop normal corrections at the printable boundary, even if
            # the force estimate lags while crossing the front tab.
            size = BED_SIZE * 1000.
            a = math.radians(params['direction_deg'])
            self.bed_run = self.length
            for x, dx in ((params['x_mm'], math.cos(a)), (params['y_mm'], math.sin(a))):
                if not 0. <= x <= size:
                    self.bed_run = 0.
                elif abs(dx) > 1.e-8:
                    self.bed_run = min(self.bed_run, ((size if dx > 0 else 0.) - x) / dx)

    def checked_depth(self, offset):
        if self.clearance is None:
            return self.travel
        x = min(1.,offset / (self.length or 1.)) * (len(self.clearance)-1)
        i = min(int(x),len(self.clearance)-2)
        return float(self.clearance[i]+(x-i)*(self.clearance[i+1]-self.clearance[i]))

    def interpolate(self, grid):
        x = self.offset / (self.length or 1.) * (len(grid)-1)
        y = self.depth / self.travel * (grid.shape[1]-1)
        i, j = int(x), int(y)
        a, b = x-i, y-j
        row = (1-a)*grid[i] + a*grid[min(i+1,len(grid)-1)]
        return (1-b)*row[j] + b*row[min(j+1,len(row)-1)]

    def command(self):
        base = self.interpolate(self.q)
        if self.trim_grid is not None and self.trim:
            return base + self.trim * self.interpolate(self.trim_grid)
        return base

    def status(self):
        return dict(phase=self.phase, reason=self.reason, estimated_n=self.force,
                    target_n=self.target_n,
                    velocity=self.velocity, seek_mm_s=self.seek_rate, speed_mm_s=self.p.get('speed_mm_s'),
                    skipped_no_contact=self.skipped, max_measured_depth_mm=self.max_measured,
                    command_limit_mm=self.command_limit, search_limit_mm=self.search_limit,
                    press_mm=self.press_mm, displacement_mm=self.displacement, grid_travel_mm=self.travel, approach_mm_s=self.p['seek_mm_s'],
                    swept_mm=self.swept, peak_abs_n=self.peak_force,
                    pull_start_n=self.pull_start_n, pull_start_mm=self.pull_start_mm,
                    depth_mm=self.depth, stroke_mm=self.offset, contact_mm=self.contact_mm,
                    measured_depth_mm=self.actual_depth, level_depth_mm=self.level,
                    search_start_mm=self.search_start, measured_contact_mm=self.touch_depth,
                    press_endpoint_mm=self.press_endpoint,
                    max_press_command_mm=self.max_press_command, max_press_measured_mm=self.max_press_measured,
                    jaw_depth_delta_mm=self.jaw_gap, touchdown_delta_mm=self.touchdown_gap,
                    wrist_compliant=self.floating, max_wrist_follow_rad=self.float_peak,
                    on_bed_mm=self.on_bed_mm, loaded_mm=self.loaded_mm,
                    on_bed_mean_n=self.force_distance/self.on_bed_mm if self.on_bed_mm else None)

    def update(self, sample, now):
        if not sample or not 0 <= now-sample['stamp'] < .1:
            raise ValueError('Stale joint torque feedback')
        t = sample['stamp']
        if self.last is not None and t <= self.last:
            return self.command()
        dt = min(t-self.last,.04) if self.last else 0.
        self.last = t
        if self.start is None:
            self.start = t
        p = self.p
        raw = np.asarray([sample[k] for k in ('torque_nm','gravity_nm','speed_rad_s','position_rad')],float)
        if raw.shape != (4,6) or not np.isfinite(raw).all():
            raise ValueError('Incomplete torque feedback')
        tracking_error = raw[3]-self.interpolate(self.q)
        if max(abs(raw[3]-self.command())) > .055:
            raise ValueError('Contact tracking error')
        if self.depth_rows is not None:
            self.actual_depth = self.depth + float(self.interpolate(self.depth_rows) @ tracking_error)
            if self.jaw_rows is not None:
                row = self.interpolate(self.jaw_rows)
                half_gap = self.jaw_bias + float(row @ tracking_error)
                self.jaw_gap = 2. * half_gap
                self.actual_depth += abs(half_gap) - abs(self.jaw_bias)
                if self.trim_grid is not None:
                    # Encoder error is relative to the nominal grid, including
                    # any roll already applied. Close it about the tip midpoint.
                    roll = self.interpolate(self.trim_grid)
                    gain = float(row @ roll)
                    supported = self.bed_run is None or self.offset < self.bed_run
                    self.floating = bool(p.get('float_wrist') and self.offset==0.
                                         and self.phase=='stroke' and self.touch_depth is not None
                                         and abs(roll[5])>1.e-5)
                    if self.floating:
                        # Follow the measured J6 angle instead of opposing the
                        # first edge to land. The checked roll pivot compensates
                        # the other joints about the edge, keeping motor damping
                        # and gravity support. Level feedback resumes on pull.
                        follow = float(tracking_error[5]/roll[5])
                        self.trim = max(-1.,min(1.,self.trim+max(-2.*dt,min(2.*dt,follow-self.trim))))
                        self.float_peak = max(self.float_peak,abs(float(self.trim*roll[5])))
                    elif self.phase in ('approach','seek','stroke') and supported and gain > .01:
                        step = -half_gap/gain * min(1.,dt/.16)
                        self.trim = max(-1.,min(1.,self.trim+max(-2.*dt,min(2.*dt,step))))
                    else:
                        self.trim = math.copysign(max(0., abs(self.trim)-2.*dt), self.trim)
            if self.phase in ('approach','seek'):
                self.max_measured = self.actual_depth if self.max_measured is None else max(self.max_measured,self.actual_depth)
        effort = raw[0]-raw[1]
        if self.phase == 'tare':
            if t-self.start > 3.:
                raise ValueError('Cannot tare a moving arm')
            # RS instantaneous speeds have short spikes even at settled HOLD.
            # Require a stationary encoder window and low signed mean speed.
            self.zeros.append((raw[3],raw[2],effort))
            if len(self.zeros) == self.zeros.maxlen:
                angles, speeds, efforts = zip(*self.zeros)
                if (np.max(np.ptp(angles,axis=0)) < .00065
                        and np.max(np.abs(np.mean(speeds,axis=0))) < .06):
                    self.bias = np.median(efforts,axis=0)
                    self.phase = 'approach' if self.slow_at else 'seek'
            return self.q[0,0]
        measured = float(self.interpolate(self.project) @ (effort-self.bias))
        self.force += .5*(measured-self.force)
        # At equal trigger and holding force the low-pass estimate approaches
        # the threshold from below. Use two consecutive fresh samples for
        # touchdown in that mode. Keep the filtered signal for force control.
        threshold = p['contact_n']
        touched = (measured >= threshold - 1e-9 if p.get('target_n') == threshold
                   else self.force >= threshold)
        step = p['seek_mm_s']*dt
        if self.phase in ('approach','seek','stroke'):
            self.peak_force = max(self.peak_force,abs(measured))
            if abs(measured) >= p['limit_n']:
                self.reason = 'Contact force limit'
            elif t-self.start > 5. + self.travel/self.seek_rate + self.travel/p['seek_mm_s'] + 2*self.length/p.get('speed_mm_s',1.):
                self.reason = 'Contact timeout'
            if self.reason:
                self.phase = 'lift'
        # A taught plane is the position reference. Effort is monitored above,
        # but never increases travel or changes the command when the edge clears.
        if self.displacement and self.phase in ('seek','stroke'):
            if self.phase == 'seek':
                if self.depth < self.endpoint:
                    self.depth = min(self.endpoint, self.depth + step)
                else:
                    self.depth = min(self.travel, self.depth + self.seek_rate*dt)
                self.max_press_command = max(0., self.depth - self.endpoint)
                if self.depth >= self.travel:
                    self.phase = 'stroke'
            else:
                self.advance_pull(min(self.length-self.offset, dt*p['speed_mm_s']))
            return self.command()
        if self.phase == 'approach' and self.search_start is not None:
            # A loaded joint can reach the force threshold well before the
            # edge is at the bed. Measure descent from the encoder Jacobian.
            if self.actual_depth >= self.search_start:
                self.count = 0
                self.phase = 'seek'
            else:
                self.count = self.count + 1 if touched else 0
                if self.count >= 2 or self.depth >= self.search_limit:
                    self.reason = ('Resistance above contact start' if self.count >= 2
                                   else 'Gripper edge did not reach contact start')
                    self.phase = 'lift'
                elif not touched:
                    rate = self.seek_rate if self.depth >= self.slow_at else p['seek_mm_s']
                    if p.get('float_wrist'):
                        # Bring the levelled edge down without a step in velocity
                        # directly after the stationary torque measurement.
                        self.approach_rate = min(rate, self.approach_rate+dt*p['seek_mm_s']/.25)
                        rate = self.approach_rate
                    self.depth = min(self.search_limit, self.depth + rate*dt)
                return self.command()
        elif self.phase == 'approach' and (self.depth >= self.slow_at or self.actual_depth >= self.slow_at
                                          or touched):
            self.phase = 'seek'
        if self.phase == 'approach':
            self.depth = min(self.slow_at,self.depth+step)
        elif self.phase == 'seek':
            if touched:
                self.count += 1
                if self.count >= 2 and self.search_start is not None and self.actual_depth < self.search_start:
                    self.reason, self.phase = 'Resistance above contact start', 'lift'
                elif self.count >= 2:
                    self.contact_mm = self.depth
                    self.touch_depth = self.actual_depth
                    if self.press_mm:
                        # Command and encoder depth differ under load. Latch both
                        # origins once, on the same confirmed contact sample.
                        self.command_limit = min(self.checked_depth(self.offset), self.contact_mm + self.press_mm)
                        if self.press_during_pull and self.clearance is not None:
                            self.command_limit = min(self.command_limit, float(self.clearance.min()))
                        self.press_endpoint = min(self.travel, self.touch_depth + self.press_mm)
                    self.touchdown_gap = self.jaw_gap
                    self.phase = 'stroke' if self.length else 'lift'
            elif self.depth >= self.search_limit or (self.actual_depth is not None and self.actual_depth >= self.endpoint):
                if self.body_probe:
                    # A position probe ends at the requested measured height
                    # or earlier on contact. There is no lateral stroke.
                    if self.actual_depth < self.endpoint:
                        self.reason = 'Position probe exhausted tracking compensation'
                    self.phase = 'lift'
                elif self.require_touchdown:
                    # The encoder can lag the setpoint. Hold the checked lower
                    # endpoint briefly for fresh effort samples, never drag in air.
                    self.count = 0
                    if self.seek_limit_at is None:
                        self.seek_limit_at = t
                    if t-self.seek_limit_at >= .3:
                        self.skipped = True
                        self.phase = 'lift'
                elif self.finish_sweep:
                    self.phase = 'stroke'
                else:
                    self.reason, self.phase = 'No contact within travel', 'lift'
            else:
                self.count = 0
                self.depth = min(self.search_limit,self.depth+self.seek_rate*dt)
            if self.phase == 'stroke' and self.actual_depth is not None:
                self.level = self.endpoint if self.contact_mm is None else min(self.press_endpoint, self.actual_depth)
                if self.bed_run and not self.require_touchdown:
                    self.press_start = t
        elif self.phase == 'stroke':
            if self.press_mm and self.offset < self.bed_run:
                self.max_press_measured = max(self.max_press_measured, self.actual_depth - self.touch_depth)
            advance = min(self.length-self.offset, dt*p['speed_mm_s'])
            if self.press_during_pull:
                # MIT position command: follow a line from touchdown to the lip.
                # Beyond the lip retain Z. No preload dwell or force regulator.
                if self.velocity is not None:
                    advance = min(advance, self.last_advance + step)
                slope = (self.command_limit-self.contact_mm)/self.bed_run if self.bed_run else 0.
                if slope > 0. and self.offset < self.bed_run:
                    advance = min(advance, step/slope)
                self.last_advance = advance
                goal = self.contact_mm + slope*min(self.offset+advance,self.bed_run)
                self.level = min(self.press_endpoint,self.touch_depth+goal-self.contact_mm)
                if self.actual_depth >= self.press_endpoint:
                    goal = min(goal,self.depth-(self.actual_depth-self.press_endpoint))
                self.depth = max(0.,min(self.depth+step,max(self.depth-step,goal)))
                self.max_press_command = max(self.max_press_command,self.depth-self.contact_mm)
                self.advance_pull(advance)
                return self.command()
            # The end of the supported stroke is the bed edge. Any remaining
            # travel merely clears the lip, without seeking more pressure.
            fraction = min(1., self.offset / (self.bed_run or self.length))
            self.target_n = p['target_n'] + (p.get('end_target_n',p['target_n'])-p['target_n'])*fraction
            adjustment = (self.target_n-self.force)*p['gain_mm_s_n']*dt
            touching = self.force >= .5*p['contact_n']
            if self.press_mm and (not touching or measured < .5*p['contact_n']
                    or self.actual_depth >= self.press_endpoint or self.offset + advance >= self.bed_run):
                adjustment = min(0., adjustment)
            loading = (self.press_mm and self.offset == 0. and self.contact_mm is not None
                       and self.depth < self.command_limit and adjustment > 0.
                       and measured < self.target_n)
            if loading and 'end_target_n' not in p:
                step = self.seek_rate*dt
            # Do not follow the falling force down over a free edge.
            if self.finish_sweep and (not touching or measured < .5*p['contact_n']):
                adjustment = min(0., adjustment)
            if self.level is not None:
                # Contact may arrive during the first few millimetres if the
                # gripper lagged behind the seek. Latch its measured plane once.
                if self.contact_mm is None:
                    self.count = self.count + 1 if touched else 0
                    if self.count >= 2:
                        self.contact_mm = self.depth
                        self.level = min(self.travel, self.actual_depth)
                if self.bed_run is not None:
                    # Give measured depth and torque a short chance to catch
                    # up at the start. Never block a missing-line sweep.
                    if self.press_start is not None:
                        if t-self.press_start < .16 and (self.contact_mm is None or self.force < p['target_n']):
                            advance = 0.
                        else:
                            self.press_start = None
                    if self.offset+advance >= self.bed_run:
                        adjustment = min(0., adjustment)
                    elif self.contact_mm is not None and adjustment > 0. and touching:
                        # A fixed first-contact plane can cancel every positive
                        # admittance step. Let it follow the load inside the grid.
                        self.level = min(self.press_endpoint, self.level + min(step, adjustment))
                # The planned joint grid is flat, but gravity and joint friction
                # shift the measured tips. Correct towards the contact plane
                # within the checked grid. Unloading always has priority.
                error = self.level - self.actual_depth
                tracked = self.require_touchdown and p.get('tracking_mm') and self.contact_mm is not None
                if self.velocity is not None:
                    # Start with a short step to observe sag. Anticipate at
                    # most one step of additional droop, never push down to
                    # compensate for unloading as the fingertips leave the bed.
                    advance = min(advance, self.last_advance + step)
                    sag = self.actual_depth - self.depth
                    if not tracked and self.last_advance and self.previous_sag is not None:
                        slope = (sag-self.previous_sag)/self.last_advance
                        error -= advance * min(1.,max(0.,slope))
                    self.previous_sag = sag
                    self.last_advance = advance
                relief = min(p['speed_mm_s']*dt, max(0., -error))
                if tracked:
                    # During compliant contact, reducing the setpoint itself
                    # increases (actual - commanded). Feeding that difference
                    # back as predicted sag repeatedly retracts the fingers.
                    # Use only measured plane error, rate limited in mm/s.
                    # Retain immediate relief at the measured lower endpoint.
                    relief = max(min(relief, self.seek_rate*dt),
                                 min(relief, max(0., self.actual_depth-self.press_endpoint)))
                if relief:
                    adjustment = min(adjustment, -relief)
                elif adjustment > 0.:
                    adjustment = min(adjustment, error)
                step = max(step, relief)
            previous_depth = self.depth
            if self.clearance is not None and self.contact_mm is not None:
                next_depth = min(self.contact_mm + self.press_mm, self.checked_depth(self.offset+advance))
                if next_depth < self.depth-step and advance>0.:
                    # Let the vertical axis follow a decreasing clearance
                    # envelope at its normal speed rather than jumping.
                    advance *= step/(self.depth-next_depth)
                    next_depth = min(self.contact_mm + self.press_mm, self.checked_depth(self.offset+advance))
                self.command_limit = next_depth
            if (self.press_mm and self.offset >= self.bed_run and 'end_target_n' in p
                    and self.actual_depth <= self.press_endpoint and abs(measured) < self.target_n):
                # Carry the last setpoint through the exit without chasing
                # the lost load. Keep encoder-based overtravel relief.
                adjustment = 0.
            self.depth = min(self.command_limit,max(0.,self.depth+max(-step,min(step,adjustment))))
            if self.press_mm and self.offset < self.bed_run:
                self.max_press_command = max(self.max_press_command, self.depth - self.contact_mm)
            if loading and self.depth > previous_depth:
                self.last_advance = 0.
                return self.command()
            if touching or self.finish_sweep:
                self.advance_pull(advance)
            elif self.depth >= self.command_limit:
                self.reason, self.phase = 'Lost surface contact', 'lift'
        elif self.phase == 'lift':
            self.depth = max(0.,self.depth-step)
            if not self.depth:
                complete = not self.reason and self.offset >= self.length
                self.phase = 'done' if complete and direct_retreat(p) else 'return'
        elif self.phase == 'return':
            self.offset = max(0.,self.offset-p.get('speed_mm_s',1.)*dt)
            if not self.offset:
                self.phase = 'failed' if self.reason else 'done'
        return self.command()

    def advance_pull(self, advance):
        if self.pull_start_n is None and advance > 0.:
            self.pull_start_n, self.pull_start_mm = self.force, self.depth
        if self.bed_run is not None:
            distance = min(advance, max(0., self.bed_run-self.offset))
            self.on_bed_mm += distance
            self.force_distance += distance*self.force
            if self.force >= self.p['contact_n']:
                self.loaded_mm += distance
        self.offset = min(self.length,self.offset+advance)
        self.swept = self.offset
        if self.offset >= self.length:
            self.phase = 'lift'
