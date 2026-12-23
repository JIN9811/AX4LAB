"""Validated SI-unit trajectories, independent of ROS and Kit."""
import bisect
import math


class Path:
    def __init__(self, names, points, limits, measured):
        self.names = list(names)
        if not names or len(set(names)) != len(names) or any(n not in limits or n not in measured for n in names):
            raise ValueError('Unknown, duplicate or missing joints')
        if not points or len(points) > 100000:
            raise ValueError('Expected 1..100000 trajectory points')
        self.points = [(float(t), list(q), list(v)) for t, q, v in points]
        last = -1.
        for t, q, v in self.points:
            if not math.isfinite(t) or t < 0 or t <= last or t > 3600:
                raise ValueError('Times must be finite, increasing and within one hour')
            last = t
            if len(q) != len(names) or v and len(v) != len(names) or not all(math.isfinite(x) for x in q + v):
                raise ValueError('Invalid position or velocity vector')
            for n, x in zip(names, q):
                if not limits[n][0] - 1e-7 <= x <= limits[n][1] + 1e-7:
                    raise ValueError(f'{n} exceeds position limits')
        start = [measured[n] for n in names]
        if not all(math.isfinite(x) for x in start):
            raise ValueError('Measured state is not finite')
        if self.points[0][0] > 0:
            self.points.insert(0, (0., start, []))
        elif any(abs(x-y) > (.005 if 'gripper' in n else .1) for n, x, y in zip(names, start, self.points[0][1])):
            raise ValueError('Trajectory starts away from measured state')
        self.times = [p[0] for p in self.points]
        self.duration = self.times[-1]
        # Check exact cubic extrema, not just the submitted knot positions.
        for a, b in zip(self.points, self.points[1:]):
            for i, n in enumerate(names):
                c = self.coefficients(a, b, i)
                roots = []
                if abs(c[3]) > 1e-14:
                    d = 4*c[2]*c[2]-12*c[3]*c[1]
                    if d >= 0:
                        roots = [(-2*c[2]+s*math.sqrt(d))/(6*c[3]) for s in (-1, 1)]
                elif abs(c[2]) > 1e-14:
                    roots = [-c[1]/(2*c[2])]
                for u in roots:
                    if 0 < u < 1:
                        q = c[0]+u*(c[1]+u*(c[2]+u*c[3]))
                        if not limits[n][0]-1e-7 <= q <= limits[n][1]+1e-7:
                            raise ValueError(f'{n} cubic segment exceeds limits')

    @staticmethod
    def coefficients(a, b, i):
        delta = b[1][i]-a[1][i]
        if not a[2] or not b[2]:
            return a[1][i], delta, 0., 0.
        dt = b[0]-a[0]
        v0, v1 = a[2][i]*dt, b[2][i]*dt
        return a[1][i], v0, 3*delta-2*v0-v1, -2*delta+v0+v1

    def sample(self, t):
        if t >= self.duration:
            return list(self.points[-1][1]), [0.] * len(self.names)
        index = min(max(0, bisect.bisect_right(self.times, t)-1), len(self.points)-2)
        a, b = self.points[index:index+2]
        dt = b[0]-a[0]
        u = max(0., (t-a[0])/dt)
        q, v = [], []
        for i in range(len(self.names)):
            c = self.coefficients(a, b, i)
            q.append(c[0]+u*(c[1]+u*(c[2]+u*c[3])))
            v.append((c[1]+u*(2*c[2]+u*3*c[3]))/dt)
        return q, v
