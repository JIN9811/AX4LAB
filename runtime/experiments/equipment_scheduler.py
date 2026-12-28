"""Equipment availability and release forecasts. Only the queue owner can dispatch."""

from __future__ import annotations

from dataclasses import dataclass


def free_routes(routes, occupied):
    """A printer and its pickup station must both be available."""
    busy = [r["route"] for r in occupied]
    return [
        r
        for r in routes
        if not any(
            r["station"] == other["station"] or r["printer"] == other["printer"] for other in busy
        )
    ]


@dataclass(frozen=True)
class ReleaseForecast:
    """Elapsed seconds from test start, including work on the next part."""

    print_s: float
    test_s: float
    prepare_s: float
    design_s: float
    bo_s: float
    after_test_s: float

    def choices(self, *, measured, pending, adaptive, unavailable_s=0):
        def offer(delay, extra):
            return {
                "estimated_print_finish_s": round(
                    max(unavailable_s, delay) + self.prepare_s + self.print_s
                ),
                "measured": measured + extra,
                "pending": pending - extra,
            }

        return {
            "release": offer(self.design_s + (self.bo_s if adaptive else 0), 0),
            "await_result": offer(self.test_s + self.after_test_s + self.design_s, 1),
        }


class EquipmentScheduler:
    """One serial test cell and independent printer slots for a reviewed workcell."""

    def __init__(self, routes, settings):
        self.routes = routes
        self.forecast = ReleaseForecast(**settings["forecast"]) if settings else None
        self.active = None
        self.released = None

    def available(self, rows):
        # A transferred part still owns the shared robot/UTM tail. Only its
        # printer slot becomes free when placement has been confirmed.
        occupied = [r for r in rows if r["status"] != "accepted" and r["n"] != self.released]
        order = len(rows) % len(self.routes)
        available = free_routes(self.routes[order:] + self.routes[:order], occupied)
        if not available:
            raise RuntimeError("Both printer slots are occupied")
        return available

    def assign(self, rows):
        return self.available(rows)[0]

    def begin(self, row):
        if self.active is not None:
            raise RuntimeError("The shared test station is occupied")
        self.active = row["n"]
        self.released = None

    def placed(self, ordinal):
        if self.active != ordinal or self.released is not None:
            raise RuntimeError("This transfer does not own the test station")
        self.released = ordinal

    def finish(self):
        self.active = self.released = None
