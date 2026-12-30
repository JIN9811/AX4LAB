"""Compile linked saved tasks into one ordinary tree, without nested run requests."""
from .model import InvalidTask
from .contact import CONTACT_TYPES, match_overlap, validate_overlap


def nodes(root):
    yield root
    for child in root["children"]:
        yield from nodes(child)


def overlap(node):
    return (node['params'].get('mtc') or {}).get('during_grasp') if node['type']=='MtcTransfer' else None


def has_calls(task):
    return any(node["type"] == "CallTask" or overlap(node) is not None for node in nodes(task["root"]))


def expand_calls(task, fetch):
    """Use the call site's ID for the callee root so native feedback lights the block.

    The caller holds the store lock. Read each definition once and namespace
    descendants per invocation. The original task, child parameters and layouts
    are never edited. Only the caller's layout belongs to the expanded tree.
    """
    if not has_calls(task):
        return task, []
    reserved = {n["id"] for n in nodes(task["root"])}
    cache, calls = {}, []
    count = 0

    def expand(node, path, depth, owner=None):
        nonlocal count
        count += 1
        if count > 256 or depth > 24:
            raise InvalidTask("Expanded task exceeds 256 nodes or 24 levels.", owner or node["id"])
        ident = node["id"]
        if owner:
            # A repeated call may have identical child IDs, even at the same depth.
            ident = f"c{count}_{node['id']}"[:64]
            suffix = 0
            while ident in reserved:
                suffix += 1
                ident = f"c{count}_{suffix}_{node['id']}"[:64]
            reserved.add(ident)
        while node["type"] == "CallTask":
            owner = owner or ident
            target = node["params"]["task_id"]
            if target in path:
                raise InvalidTask("Circular task call: " + " → ".join((*path, target)), owner)
            if target not in cache:
                try:
                    saved = fetch(target)
                except FileNotFoundError as exc:
                    raise InvalidTask(f"Called task '{target}' is missing.", owner) from exc
                if saved.get("archived_at"):
                    raise InvalidTask(f"Called task '{target}' is archived.", owner)
                cache[target] = saved
            saved = cache[target]
            calls.append(dict(node_id=ident, owner_id=owner, task_id=target,
                              name=saved["task"]["name"], revision=saved["revision"]))
            path = (*path, target)
            node = saved["task"]["root"]
        if overlap(node) is not None:
            target=validate_overlap(overlap(node))
            entry=expand(dict(id=ident,type='CallTask',params={'task_id':target},children=[]),
                         path,depth+1,owner or ident)
            while entry['type']=='Sequence' and len(entry['children'])==1:
                entry=entry['children'][0]
            if entry['type'] not in CONTACT_TYPES:
                raise InvalidTask('Select a single force motion to run during inference.',ident)
            payload=dict(task_id=target,revision=cache[target]['revision'],kind=entry['type'],params=entry['params'])
            try: match_overlap(node['params'],payload)
            except ValueError as exc: raise InvalidTask(str(exc),ident) from exc
            node={**node,'params':{**node['params'],'mtc':{**node['params']['mtc'],'during_grasp':payload}}}
        return {**node, "id": ident, "children": [
            expand(child, path, depth + 1, owner) for child in node["children"]
        ]}

    result = {**task, "root": expand(task["root"], (task["id"],), 1)}
    return result, calls


def call_revisions(calls):
    return {c["task_id"]: c["revision"] for c in calls}


def call_profile(root):
    """Only the distinct execution modes are needed by the task picker and toolbar."""
    steps = {}
    for node in nodes(root):
        if node["children"]:
            continue
        params = {k: v for k, v in node["params"].items() if k in ("mode", "operation")}
        steps[node["type"], params.get("mode"), params.get("operation")] = {
            "type": node["type"], "params": params,
        }
    return list(steps.values())
