"""Capture the existing FIFO job receipt around a disconnected adapter command."""
from experiments.disconnected_lab.adapters import MassHold


class CommandLog:
    def __init__(self, queue, run_id, experiment_id, session_id):
        self.queue = queue
        self.identity = {"run_id": run_id, "experiment_id": experiment_id, "session_id": session_id or run_id}
        self.jobs = []

    def call(self, device, tool, evidence, operation, *, command_id=None):
        def handle(_payload):
            try:
                return {"value": operation()}
            except MassHold as exc:
                return {"ok": False, "status": "waiting_mass", "reason": str(exc)}

        result = self.queue.submit_sync(device=device, tool_name=tool, payload=self.identity, handler=handle)
        receipt = {**result["job"], "evidence": evidence}
        if command_id is not None:
            receipt["command_id"] = command_id
        self.jobs.append(receipt)
        if result.get("status") == "waiting_mass":
            raise MassHold(result["reason"])
        return result["value"]
