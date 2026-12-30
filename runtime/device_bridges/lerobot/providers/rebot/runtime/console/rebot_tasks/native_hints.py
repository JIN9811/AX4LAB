"""Optional planning hints derived from saved, validated BT definitions."""
import logging
import xml.etree.ElementTree as ET

from .model import to_xml
from .store import atomic_json


def _native(element):
    if element.tag == "MtcTask" and element.get("operation") == "run":
        return dict(node=element.attrib["name"], spec=element.attrib["mtc_task_spec"],
                    velocity=float(element.attrib["velocity"]), acceleration=float(element.attrib["acceleration"]))


def _branches(element):
    if element.tag == "Fallback":
        for branch in element:
            yield from _branches(branch)
    else:
        yield element


def _pairs(element):
    if element.tag == "Sequence":
        for before, after in zip(element, list(element)[1:]):
            for branch in _branches(before):
                transfer = branch[-1] if branch.tag == "Sequence" and len(branch) else branch
                if transfer.tag != "MtcTransfer" or not transfer.get("through_home_to"):
                    continue
                for successor in _branches(after):
                    hint = _native(successor)
                    if hint:
                        yield dict(transfer=transfer.attrib["name"], **hint)
    for child in element:
        yield from _pairs(child)


def hints(saved):
    task, revision = saved["task"], saved["revision"]
    tree = ET.fromstring(to_xml(task, execution_revision=revision)).find("BehaviorTree")[0]
    for branch in _branches(tree):
        first = branch
        while len(first) and first.tag in ("Sequence", "Fallback"):
            first = first[0]
        hint = _native(first)
        if hint:
            yield dict(transfer="", **hint)
    for pair in _pairs(tree):
        yield dict(task=task["id"], revision=revision, **pair)


def refresh(store):
    """No dependency on hint availability for saving or running a task."""
    try:
        with store.lock:
            result = []
            for item in sorted(store.list(), key=lambda x: x["updated_at"], reverse=True):
                try:
                    result.extend(list(hints(store.execution_snapshot(item["id"])[0])))
                except (KeyError, ValueError, IndexError, TypeError):
                    continue
            atomic_json(store.path / ".native-hints.json", result)
    except Exception:
        logging.exception("Cannot refresh native planning hints")
