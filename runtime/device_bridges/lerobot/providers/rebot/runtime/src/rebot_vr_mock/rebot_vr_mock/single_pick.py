"""Single observation pick ordering. A contact estimate is required before lift."""
def run_single_pick(ops):
    ops.observe()
    ops.capture()
    ops.prepare()  # Reject an existing attachment before opening a held object.
    ops.open()
    plan=ops.select()  # Plan using the opening actually reached by both fingers.
    ops.approach(plan)
    if not ops.close():raise RuntimeError('No fresh gripper contact estimate; lift not executed')
    ops.lift(plan)


class ClosureEvidence:
    """Closing obstruction estimate, not a force sensor or proof of secure grasp.

    Only use after a close command, with fresh healthy motor feedback.
    Repeated timestamps cannot accumulate dwell; gaps and motion reset it.
    """
    def __init__(self):
        self.last = None
        self.since = None
        self.low = self.high = None

    def update(self, position, stamp):
        import math
        if not all(math.isfinite(v) for v in (position, stamp)):
            self.__init__()
            return False
        if self.last is not None and stamp == self.last:
            return False
        gap = self.last is None or not 0 < stamp-self.last <= .5
        self.last = stamp
        if position <= .15:
            self.since = None
            return False
        if gap or self.since is None:
            self.since = stamp
            self.low = self.high = position
            return False
        self.low = min(self.low, position)
        self.high = max(self.high, position)
        if self.high-self.low > .03:
            self.since = stamp
            self.low = self.high = position
            return False
        return stamp-self.since >= .5
