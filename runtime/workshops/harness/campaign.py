"""Local teaching handoffs, separate from AX4LAB's live run storage."""
import json
from pathlib import Path
from uuid import uuid4

import workshop as lab

ROOT = Path.cwd() / "results" / "campaign"
ROOT.mkdir(parents=True, exist_ok=True)
SAMPLE = lab.DATA / "examples"


def previous(number, use_room=True):
    """Prefer a participant's saved result and identify the packaged input when starting midway."""
    filename = f"{number:02}.json"
    local = ROOT / filename
    path = local if use_room and local.is_file() else SAMPLE / filename
    packet = json.loads(path.read_text(encoding="utf-8"))
    print("Room handoff" if path == local else "Bundled example", filename, "·", packet["specimen_id"])
    return packet


def save(number, packet):
    """Publish only a completed result. Later notebooks read it when their Setup runs."""
    target = ROOT / f"{number:02}.json"
    temporary = ROOT / (uuid4().hex + ".tmp")
    temporary.write_text(json.dumps(packet, allow_nan=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(target)
    print(f"Saved results/campaign/{target.name}")


class Journal:
    """Send actual cell outputs and their source function names to the paired inspector."""
    def __init__(self, lesson, packet, question):
        self.lesson, self.packet, self.question = lesson, packet, question
        self.rows = []
        self.publish()

    def step(self, title, function, values):
        # Rerunning an earlier step invalidates the downstream display for this kernel.
        i = next((i for i, row in enumerate(self.rows) if row["title"] == title), len(self.rows))
        self.rows[i:] = [{"title": title, "function": function, "values": values}]
        self.publish()

    def publish(self):
        lab.publish(self.lesson, "Rehearsal", self.packet, question=self.question,
                    turn={"study": self.rows}, note="Read-only comparison" if self.lesson == 12 else "Classroom data · no device commands")
