"""One reservation policy and evidence window for both workcell transports."""

from __future__ import annotations

import asyncio
from statistics import median

from experiments.workcell_model import commissioning, duration_ratios, evidence, history, predict, profile
from orchestrator.state import Mode


class Operations:
    def __init__(self, state, adaptive, settings, root):
        self.state = state
        self.adaptive = adaptive
        self.report = adaptive.report
        self.live = state.mode == Mode.LIVE
        self.adaptive.on_failure = self.failed_print
        self.root = root
        self.dynamic = settings.get("dynamic_assignment", False)
        self.printers = {r["printer"] for r in adaptive.equipment.routes}
        self.samples = []
        self.window = max(1, int(settings.get("record_window", 128)))
        self.pending = []
        self.flush = None
        self.keep = int(settings.get("active_handoffs", 24))
        self.compactor = None
        self.report["optimization"] = dict(settings.get("optimization") or {})
        self.report.setdefault("assignments", [])
        self.report.setdefault("cost_samples", [])
        self.report.setdefault("archived", {})

    async def start(self, spec, count):
        from experiments.workcell_estimates import read_history
        self.samples = await asyncio.to_thread(history, self.root, self.printers)
        prior = await asyncio.to_thread(read_history, self.root, self.printers)
        if prior:
            self.adaptive.history.update(prior)
        self.select_costs(spec)
        routes = self.adaptive.equipment.routes
        estimates = [self.estimate(r, spec) for r in routes]
        if "twin" not in self.report:
            shared = dict(self.adaptive.defaults)
            for stage in ("test_s", "after_test_s"):
                learned = [values[stage] for values in prior.values() if values.get(stage)]
                if learned:
                    shared[stage] = median(learned)
            self.report["twin"] = commissioning(count, estimates, shared)

    @property
    def contract(self):
        return self.state.run_metadata.get("orchestrator_design_contract") or {}

    def select_costs(self, spec):
        key = profile(spec, self.contract)
        prior = [s for s in self.samples if s["profile"] == key and s["run"] != self.state.run_id]
        current = [s for s in self.report["cost_samples"] if s.get("run") == self.state.run_id
                   and s.get("profile") == key]
        self.report["cost_samples"] = (prior[::-1] + current)[-self.window:]

    def calibrate(self, rows):
        for row in rows:
            if row["status"] != "printing":
                continue
            n = row["n"]
            if n in self.adaptive.calibration:
                continue
            printer = row["route"]["printer"]
            contract = (row.get("snapshot") or {}).get("orchestrator_design_contract") or self.contract
            key = profile(row["spec"], contract)
            binding = (row.get("packet") or {}).get("device_assignment") or {}
            ratios = duration_ratios(self.report["cost_samples"], printer, key, binding.get("revision"))
            factor = median(ratios) if ratios else 1
            self.adaptive.calibration[n] = factor
            self.report.setdefault("printer_calibration", {})[printer] = dict(
                ordinal=n, samples=len(ratios), duration_factor=factor)

    def estimate(self, route, spec):
        costs = {**self.adaptive.defaults, **self.adaptive.history.get(route["printer"], {})}
        return predict(route, spec, self.contract, self.report["cost_samples"], costs)

    def rank(self, free, spec, ordinal, *, pinned=False):
        pairs = [(r, self.estimate(r, spec)) for r in free]
        if self.dynamic and not pinned:
            pairs.sort(key=lambda pair: pair[1]["placed_s"])
        entries = self.report["assignments"]
        if entries and entries[-1]["ordinal"] == ordinal:
            entries.pop()
        entries.append(dict(ordinal=ordinal, pinned=pinned, estimates=[p for _, p in pairs]))
        return [r for r, _ in pairs]

    def failed_print(self, row, telemetry):
        """Only an explicit failed state bound to the running job is a failed print."""
        from experiments.transfer_mass import job_id

        task = job_id(row.get("packet") or {})
        if (not self.live or not task or task != telemetry.get("task_id")
                or telemetry.get("job_matches_current") is not True
                or str(telemetry.get("state")).upper() not in {"FAIL", "FAILED"}):
            return
        if any(s.get("run") == self.state.run_id and s.get("ordinal") == row["n"]
               for s in self.report["cost_samples"]):
            return
        item = dict(printer=row["route"]["printer"], status="failed")
        contract = (row.get("snapshot") or {}).get("orchestrator_design_contract") or self.contract
        sample = evidence(self.state, dict(row, fabrication_failed=True), item, contract, True)
        self.report["cost_samples"].append(sample)
        if self.root:
            self.pending.append(sample)
            if not self.flush or self.flush.done():
                self.flush = asyncio.create_task(self._persist(), name="workcell-costs")

    def update(self, view, rows):
        report = self.report
        items = view["items"]
        for assignment in reversed(report["assignments"]):
            n = assignment["ordinal"]
            if "selected" in assignment:
                break
            if n <= len(items):
                assignment["selected"] = items[n-1]["printer"]
        previous = report.get("cursor", {}).get("accepted", 0)
        if view["completed"] > previous:
            for item in items:
                if (item.get("accepted_order") or 0) <= previous:
                    continue
                n = item["ordinal"]
                contract = (rows[n-1].get("snapshot") or {}).get("orchestrator_design_contract") or self.contract
                sample = evidence(self.state, rows[n-1], item, contract, self.live,
                                  self.adaptive.slicer.get(n))
                report["cost_samples"].append(sample)
                if self.live and self.root:
                    self.pending.append(sample)
                self.adaptive.retire(n)
            if self.keep and (not self.compactor or self.compactor.done()):
                self.compactor = asyncio.create_task(self._pack(), name="workcell-checkpoint")
            if self.pending and (not self.flush or self.flush.done()):
                self.flush = asyncio.create_task(self._persist(), name="workcell-costs")
        self.calibrate(rows)
        report["cursor"] = dict(accepted=view["completed"], reserved=len(items),
                                pending=[r["ordinal"] for r in items if r["status"] != "accepted"])
        self.compact()

    def compact(self):
        for key in ("agents", "decisions", "assignments", "cost_samples"):
            entries = self.report[key]
            if len(entries) <= self.window:
                continue
            old = entries[:-self.window]
            active = [row for row in old if row.get("status") == "running"]
            entries[:len(old)] = active
            counts = self.report["archived"]
            counts[key] = counts.get(key, 0) + len(old) - len(active)

    async def _pack(self):
        from orchestrator.orchestrator_checkpoint import compact_consumed

        meta = self.state.run_metadata
        records = meta.get("orchestrator_checkpoints") or {}
        if len(records) <= self.keep:
            return
        # Snapshot references on the owner loop. Move serialization and compression off it.
        snapshot = dict(meta, orchestrator_checkpoints=dict(records))
        compressed = await asyncio.to_thread(compact_consumed, snapshot, keep=self.keep)
        for key, original, packed in compressed:
            if records.get(key) is original and original["status"] == "consumed":
                records[key] = packed
        self.report["archived"]["handoffs"] = sum("payload_secret" in r for r in records.values())

    async def _persist(self):
        while self.pending:
            batch, self.pending = self.pending, []
            await asyncio.to_thread(history, self.root, self.printers, batch)

    async def close(self):
        if self.compactor:
            await self.compactor
        if self.flush:
            await self.flush
        self.compact()
