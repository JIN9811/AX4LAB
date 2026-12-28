"""Finite lookahead for a bank of printers feeding one transfer and test cell.

All times are integer seconds relative to a single snapshot. This module owns
neither jobs nor devices. The queue owner applies only the first ready choice.
"""

from dataclasses import dataclass, replace
from functools import lru_cache


@dataclass(frozen=True)
class Lane:
    station: str
    printer: str
    ordinal: int
    ready: int
    print_s: int
    load_s: int
    prep_s: int
    source: str = "default"
    wait: int = 0


@lru_cache(maxsize=256)
def _solve(heads, count, spare, busy, tail):
    """Chain a refill to the previous load on that printer, never to print end."""
    from ortools.sat.python import cp_model

    model = cp_model.CpModel()
    size = len(heads)
    end = (
        busy
        + max(r[0] for r in heads)
        + (count + 1) * (max(load + refill for _, load, refill, _ in heads) + tail + 1)
    )
    ready = [r[0] for r in heads]
    finish = busy
    order, waits = [], []
    for step in range(count):
        take = [model.new_bool_var(f"p{j}_{step}") for j in range(size)]
        model.add_exactly_one(take)
        order.append(take)
        # Equal service and arrival estimates do not justify undoing the
        # reviewed first station for small differences in arm travel.
        if step == 0 and len({(t, refill, age) for t, _, refill, age in heads}) == 1:
            model.add(take[0] == 1)
        # Never leave an actionable transfer waiting for a later arrival.
        first = model.new_int_var(0, end, "first")
        model.add_min_equality(first, ready)
        start = model.new_int_var(0, end, "start")
        model.add_max_equality(start, [first, finish])
        placed = model.new_int_var(0, end, "placed")
        wait = model.new_int_var(0, end + max(r[3] for r in heads), "wait")
        waits.append(wait)
        for j, (_, load, refill, age) in enumerate(heads):
            model.add(start >= ready[j]).only_enforce_if(take[j])
            model.add(placed == start + load).only_enforce_if(take[j])
            # Reward clearing a part which has already waited for pickup.
            model.add(
                wait == start - ready[j] + (max(r[3] for r in heads) - age if step == 0 else 0)
            ).only_enforce_if(take[j])
            nxt = model.new_int_var(0, end + 1, "ready")
            model.add(nxt == (placed + refill if step < spare else end + 1)).only_enforce_if(
                take[j]
            )
            model.add(nxt == ready[j]).only_enforce_if(take[j].Not())
            ready[j] = nxt
        finish = placed + tail
    # Lexicographic objective. One second of makespan outweighs all queue time.
    weight = count * end + max(r[3] for r in heads) + 1
    model.minimize(
        (finish * weight + sum(waits)) * size + sum(j * chosen for j, chosen in enumerate(order[0]))
    )
    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    solver.parameters.max_time_in_seconds = 0.075
    if solver.solve(model) != cp_model.OPTIMAL:
        return ()
    return tuple(next(j for j, x in enumerate(step) if solver.value(x)) for step in order)


def plan(lanes, next_n, limit, *, busy, test, after, unload, horizon=6,
         pickup_window_s=0, min_saving_s=300):
    """Optimize the front of the queue, then project the rest at linear cost."""
    initial = tuple(lanes)
    first_free = next_n
    lanes = list(initial)
    spare = max(0, limit - next_n + 1)
    count = len(lanes) + spare
    if not lanes:
        return [], "idle"
    order = ()
    if len(lanes) > 1 and horizon:
        heads = tuple((r.ready, r.load_s, r.print_s + r.prep_s, r.wait) for r in lanes)
        try:
            order = _solve(heads, min(count, horizon), spare, busy, test + after)
        except (ImportError, OSError, RuntimeError, ValueError, OverflowError):
            # Missing optional runtime libraries must not prevent a pickup.
            pass
    output = []
    for step in range(count):
        j = (
            order[step]
            if step < len(order)
            else min(
                (i for i, r in enumerate(lanes) if r is not None),
                key=lambda i: (lanes[i].ready, -lanes[i].wait, i),
            )
        )
        r = lanes[j]
        start = max(r.ready, busy)
        placed = start + r.load_s
        busy = placed + test + after
        output.append(
            {
                "ordinal": r.ordinal,
                "printer": r.printer,
                "station": r.station,
                "ready_s": r.ready,
                "pickup_s": start,
                "placed_s": placed,
                "tested_s": placed + test,
                "cleared_s": placed + test + min(unload, after),
                "end_s": busy,
                "source": r.source,
            }
        )
        lanes[j] = None
        if next_n <= limit:
            lanes[j] = replace(
                r, ordinal=next_n, ready=placed + r.prep_s + r.print_s, wait=0, source="estimate"
            )
            next_n += 1
    # When the last refills fit in the horizon, a few seconds of printer
    # skew can leave the slow lane with the final print. Compare the whole
    # tail at the other receipt, including every second of idle time.
    if (order and len(initial) == 2 and 0 < spare and count <= horizon
            and pickup_window_s and output[0]["pickup_s"] == 0):
        late = max(initial, key=lambda r: r.ready)
        allowance = pickup_window_s - max(r.wait for r in initial)
        if 0 < late.ready <= allowance:
            other, engine = plan(initial, first_free, limit, busy=late.ready,
                                 test=test, after=after, unload=unload, horizon=horizon)
            gain = output[-1]["end_s"] - other[-1]["end_s"]
            if engine == "CP-SAT" and other[0]["ordinal"] == late.ordinal and gain >= max(min_saving_s, 5 * late.ready):
                other[0]["saving_s"] = gain
                return other, engine
    return output, "CP-SAT" if order else "earliest ready"
