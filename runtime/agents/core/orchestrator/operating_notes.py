"""Bind explicitly scoped operator notes to authorship of existing walk and routing tables."""
from collections import Counter
import re

from graphs.agent_edits import AddNode, Connect

_HEADER = re.compile(r"^\[([a-zA-Z][\w.-]{0,79})\]\s*(.+)$")


def read_notes(message):
    lines = [line.strip() for line in message.splitlines() if line.strip()]
    if not any(_HEADER.fullmatch(line) for line in lines):
        return {}
    notes = {}
    for line in lines:
        match = _HEADER.fullmatch(line)
        if not match:
            if notes:
                raise ValueError("Keep each routing instruction on the line with its stage heading.")
            continue
        key, text = match.groups()
        if key in notes or len(notes) == 24 or not text.strip():
            raise ValueError("Each routing instruction needs one distinct existing stage heading.")
        notes[key] = text.strip()
    return notes


def author_packet(base, previous, capabilities, notes):
    roles = base["roles"]
    active = {row.stage for row in previous.graph_edit.actions if isinstance(row, AddNode)} | set(roles.values())
    editable = active - {roles["success"], roles["failure"]}
    if set(notes) - editable - {"walk"}:
        raise ValueError("A routing instruction names an unknown or terminal owner.")
    tables = {}
    for name in notes:
        if name == "walk":
            continue
        cap = capabilities.get(name, {})
        tables[name] = {
            "published_signals": cap.get("predicates", []),
            "phases": {n: v.get("operation") for n,v in cap.get("phase_contracts", {}).items()},
            "clauses": [c.strip() for c in notes[name].split("|")],
            "current": [{"to":a.target, "when":a.when, "fallback":a.is_default}
                        for a in previous.graph_edit.actions if isinstance(a, Connect) and a.source == name]}
    if any(not all(t["clauses"]) or len(t["clauses"]) > 32 for t in tables.values()):
        raise ValueError("A routing table requires nonempty instructions within the review limit.")
    interpreted = base.get("behavioral_intent", {})
    checks = [row for row in interpreted.get("examples", ())
              if row["source"] in tables or ("walk" in notes and row.get("evidence_kind") == "procedure_handoff")]
    return {**{k:base[k] for k in ("operation","base","request","answer_to","roles","goal_link_version","findings") if k in base},
            "interpreted_checks": checks,
            "operating_notes":notes, "active_stages":sorted(active), "source_tables":tables,
            "current_visits":{str(i):s.stage for i,s in enumerate(previous.steps)}, "edit_order":list(notes),
            "instruction":"Author the routing edits for the operator's named notes. Each note replaces only its own "
            "table or the walk. Unnamed tables and all scientific inputs are retained. A walk uses zero-based "
            "original visit positions in the requested order. Each old index may be used once. For an additional "
            "visit to an existing stage, write a new {stage,purpose} step at that position. For a local insertion use "
            "insert_visits with the adjacent original indices after and before; it preserves all other visits. Preserve entry and terminal. "
            "Output changes and their goals in edit_order. Each table contains ALL intended edges, in the "
            "operator's evaluation order. Use the earlier interpretation's checkable conditions and the published phase contracts "
            "to choose the destination. A check is evidence, not an executable edit. Give each route a short public justification "
            "in the operator's language explaining why that condition leads to that destination. Avoid reasons that merely repeat a stage name. "
            "Choose exact predicates from THAT owner. Distinguish similarly named signals using their phase and published field. "
            "When clauses are separated by |, emit one edge for each in precisely that order. Use null for an unconditional path. "
            "Mark exactly one default per table; a conditional edge may also be the default. The guard still "
            "requires an explicit decision. Attribute each changed table or walk to its matching operator note. "
            "If the notes cannot be expressed, clarify. No activation or execution."}


def _enum(values):
    return {"enum":list(values)}


def edit_schema(packet):
    notes = packet["operating_notes"]
    targets = _enum(packet["active_stages"])
    variants = {}
    for source, table in packet["source_tables"].items():
        edge = _object({"when":_enum([None,*table["published_signals"]]),"target":targets,
                        "default_route":{"type":"boolean"},"reason":{"type":"string","minLength":1,"maxLength":80}})
        bounded = len(table["clauses"]) > 1
        n = len(table["clauses"])
        variants[source] = _object({"op":_enum(["outbound"]),"source":_enum([source]),
                                 "routes":{"type":"array","minItems":n if bounded else 1,"maxItems":n if bounded else 32,"items":edge}})
    if "walk" in notes:
        from agents.core.orchestrator.operator_revision import InsertVisits, Itinerary
        walk_limit = Itinerary.model_json_schema()["properties"]["steps"]["maxItems"]
        new_visit = _object({"stage":targets, "purpose":{"type":"string","minLength":1,"maxLength":200}})
        walk = _object({"op":_enum(["itinerary"]), "steps":{"type":"array","minItems":2,
            "maxItems":walk_limit,
            "items":{"anyOf":[_enum(range(len(packet["current_visits"]))), new_visit]}}})
        size = len(packet["current_visits"])
        insert_limit = InsertVisits.model_json_schema()["properties"]["visits"]["maxItems"]
        insert = _object({"op":_enum(["insert_visits"]), "after":_enum(range(size - 1)),
                          "before":_enum(range(1, size)), "visits":{"type":"array","minItems":1,
                          "maxItems":min(insert_limit, walk_limit - size),"items":new_visit}}) if 1 < size < walk_limit else None
        variants["walk"] = {"anyOf":[insert, walk]} if insert else walk
    count = len(notes)
    goals = []
    for index, text in enumerate(notes.values()):
        quote = text.split("|")[0].split(".")[0].strip()[:150]
        quote_rule = _enum([quote]) if quote and packet["request"].count(quote) == 1 else {"type":"string","minLength":1,"maxLength":160}
        goals.append(_object({"quote":quote_rule,"changes":{"type":"array","minItems":1,"maxItems":1,"items":_enum([index])},
                              "reason":{"type":"string","minLength":1,"maxLength":96}}))
    def sequence(items):
        return {"type":"array","minItems":count,"maxItems":count,"prefixItems":items,"items":False}
    authored = _object({"kind":_enum(["revise"]),"changes":sequence([variants[k] for k in notes]),"goals":sequence(goals)})
    empty = {"type":"array","maxItems":0,"items":{"type":"string"}}
    question = _object({"kind":_enum(["clarify"]), "changes":empty,"goals":empty,
                        "question":{"type":"string","minLength":1,"maxLength":300}})
    return {"anyOf":[authored,question]}


def _object(properties):
    return {"type":"object","properties":properties,"required":list(properties),"additionalProperties":False}


def decision_clauses(request, operations, actions):
    """Project clause citations only where a sealed model route matches its compiled action."""
    notes = read_notes(request)
    by_source = {}
    for index, action in enumerate(actions):
        if action["op"] == "connect":
            by_source.setdefault(action["source"], []).append((index, action))
    decisions = {}
    for operation in operations:
        if operation["op"] != "outbound" or operation["source"] not in notes:
            continue
        source = operation["source"]
        clauses = [c.strip() for c in notes[source].split("|")]
        routes = operation["routes"]
        compiled = by_source.get(source, [])
        if len(clauses) != len(routes) or len(routes) != len(compiled):
            continue
        if not all(
            all(route.get(k) == action.get(k) for k in ("target", "when", "reason"))
            and route["default_route"] == action.get("default_route", not action.get("when"))
            for route, (_, action) in zip(routes, compiled)
        ):
            continue
        for position, (clause, (index, _)) in enumerate(zip(clauses, compiled), 1):
            decisions[str(index)] = {"quote": clause, "position": position}
    return decisions


def verify_notes(packet, document):
    if document.get("kind") == "clarify":
        return
    notes = packet["operating_notes"]
    edits = document.get("changes", [])
    names = [edit.get("source") if edit.get("op") == "outbound" else
             "walk" if edit.get("op") in {"itinerary", "insert_visits"} else None for edit in edits]
    if Counter(names) != Counter(notes.keys()):
        raise ValueError("The authored edit must cover exactly the named operator notes.")
    for edit in edits:
        if edit.get("op") == "outbound":
            clauses = packet["source_tables"][edit["source"]]["clauses"]
            rows = edit.get("routes", [])
            if ((len(clauses) > 1 and len(clauses) != len(rows))
                    or sum(row.get("default_route") is True for row in rows) != 1
                    or len({r.get("when") for r in rows}) != len(rows)):
                raise ValueError("A source needs the requested number of distinct cases and exactly one default.")
    for goal in document.get("goals", []):
        indices = goal.get("changes", [])
        if (len(indices) != 1 or type(indices[0]) is not int or not 0 <= indices[0] < len(names)
                or not goal.get("quote") or goal["quote"] not in notes[names[indices[0]]]):
            raise ValueError("Each routing edit must cite text from its own operator note.")
