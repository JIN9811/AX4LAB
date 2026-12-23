"""Refine an independently authored proposal against an operator-selected reference in review."""
from collections import defaultdict, deque
from hashlib import sha256
from time import monotonic

from agents.core.orchestrator.experiment_route import ExperimentRouteProposal, Step
from app.inverse_match import registered_decisions
from graphs.agent_edits import AddNode, Connect, GraphEditProgram
from orchestrator.approval_binding import fingerprint, graph_config_digest


def port(target, predicate, fallback):
    return ("*" if fallback else "") + (predicate + " > " if predicate else "") + target


def contract_difference(program, native):
    expected, authored = defaultdict(list), defaultdict(list)
    for source, target, predicate, fallback in registered_decisions(native):
        expected[source].append(port(target, predicate, fallback))
    for action in program.actions:
        if isinstance(action, Connect):
            authored[action.source].append(port(action.target, action.when, action.is_default))
    if any(len(rows) != len(set(rows)) for rows in [*expected.values(), *authored.values()]):
        raise ValueError("Duplicate ports prevent an unambiguous reconstruction.")
    differences = {}
    for source in sorted(expected.keys() | authored.keys()):
        wanted, current = expected[source], authored[source]
        if current == wanted:
            continue
        # Stable ordinals retain priority even when two predicates lead to the same owner.
        differences[source] = {
            "current": current, "unsupported_here": [p for p in current if p not in wanted],
            "unsatisfied": [{"ordinal": i + 1, "port": p} for i, p in enumerate(wanted) if p not in current],
            "retained_order": [p for p in wanted if p in current],
        }
    return differences


def representative_steps(program, science, roles):
    """Find a bounded walk covering the experiment's operations before its successful exit."""
    outgoing = defaultdict(list)
    for action in program.actions:
        if isinstance(action, Connect):
            outgoing[action.source].append(action.target)
    # The diagram is cyclic; the itinerary illustrates one complete trial. For an owner
    # with multiple campaign-phase operations, its exact operation depends on trial state.
    entry, success, guard = (roles[k] for k in ("entry", "success", "guard"))
    stages = {s.stage for s in science.steps} - {entry, success, guard, roles.get("failure")}
    if len(stages) > 16:
        raise ValueError("Scientific itinerary exceeds the bounded synthesis domain.")
    templates = defaultdict(list)
    for step in science.steps:
        templates[step.stage].append(step)
    queue = deque([(entry, frozenset(), (entry,))])
    visited = set()
    while queue and len(visited) < 12000:
        stage, seen, path = queue.popleft()
        if (stage, seen) in visited:
            continue
        visited.add((stage, seen))
        if stage == success and seen == stages and guard in path:
            steps = []
            for role in path:
                options = templates[role]
                if options and len({s.operation for s in options}) == 1:
                    steps.append(options[0])
                else:
                    steps.append(Step(stage=role, purpose=role))
            return steps
        if len(path) >= 32:
            continue
        for target in outgoing[stage]:
            if (target == guard and seen != stages or stage == guard and target != success
                    or target == success and stage != guard):
                continue
            queue.append((target, seen | ({target} if target in stages else set()), (*path, target)))
    raise ValueError("The authored program has no bounded walk covering its reviewed scientific operations.")


def apply_decisions(science, decision, scope, changed):
    proposals = decision["outbound"]
    if set(proposals) != set(changed):
        raise ValueError("The reply must address exactly the divergent decision owners.")
    roles, caps = scope["roles"], scope["capabilities"]
    known = set(roles.values()) | set(caps)
    old = science.graph_edit
    additions = [a for a in old.actions if isinstance(a, AddNode)]
    connections = defaultdict(list)
    for action in old.actions:
        if isinstance(action, Connect):
            connections[action.source].append(action)
    for source, rows in proposals.items():
        if source not in known or not isinstance(rows, list) or len(rows) > 24:
            raise ValueError("Invalid owner or branch count.")
        fresh = []
        for row in rows:
            fallback = row.startswith("*")
            predicate, separator, target = row.removeprefix("*").rpartition(" > ")
            if target not in known or predicate and predicate not in caps.get(source, {}).get("predicates", ()):
                raise ValueError(f"Unpublished destination or observation for {source}.")
            fresh.append(Connect(op="connect", source=source, target=target, when=predicate or None,
                                 default_route=fallback, reason=decision["rationale"]))
        connections[source] = fresh
    edges = [edge for group in connections.values() for edge in group]
    used = {stage for edge in edges for stage in (edge.source, edge.target)} - set(roles.values())
    nodes = [n for n in additions if n.stage in used]
    for stage in sorted(used - {n.stage for n in nodes}):
        nodes.append(AddNode(op="add_node", stage=stage, purpose=stage))
    program = GraphEditProgram(title=old.title, actions=[*nodes, *edges])
    return science.model_copy(update={"graph_edit": program})


async def reconstruct(owner, ctx, scope, request, science, study, native, timeout, unchanged):
    if study["study_id"] != science.study_id or study["study_id"] not in scope["studies"]:
        raise ValueError("The scientific proposal and retrieved study differ. Request a new design.")
    deadline = monotonic() + timeout
    before = fingerprint(science.model_dump(exclude_none=True))
    attempts = []
    candidate = science
    # Reconstruct only differences. The first proposal already exists independently of the oracle.
    # Keep the last provider receipt even for a no-change verification of an exact initial proposal.
    for attempt in range(3):
        differences = contract_difference(candidate.graph_edit, native)
        packet = {"operation": "review_study_decisions", "request":request, "study_id":study["study_id"],
                  "study_title":study["title"], "scientific_question":science.protocol.question,
                  "roles":scope["roles"], "owner_predicates": {
                    k: scope["capabilities"].get(k,{}).get("predicates", []) for k in differences},
                  "available_destinations":sorted(set(scope["capabilities"]) | set(scope["roles"].values())),
                  "review_findings": differences,
                  "instruction":"Revise only the reported decision owners of your prior design. Return each owner's entire ordered "
                    "outbound port list. Remove unsupported choices, preserve still valid choices in retained_order and place unmet "
                    "observations at their reported 1-based ordinals. Port grammar: '*' marks the default, optional 'predicate > ' "
                    "marks its observed condition; a conditional port may also be the default. Do not promote a non-default. "
                    "If no findings, return an empty outbound object. Write one concise rationale; this is review only."}
        order_only = bool(differences) and all(not row["unsupported_here"] and not row["unsatisfied"] for row in differences.values())
        if attempt == 2 and not order_only:
            break
        if order_only:
            packet.update(operation="review_study_precedence", review_findings={}, instruction=(
                "Preserve every existing port. For each owner, move an existing port immediately before another "
                "so all precedence witnesses hold. Return explicit moves with exact port names in execution order."))
            for source, row in differences.items():
                actual = row["current"]
                wanted = row["retained_order"]
                conflicts = [[a,b] for i,a in enumerate(wanted) for b in wanted[i+1:] if actual.index(a)>actual.index(b)]
                packet["review_findings"][source] = {"current":actual, "must_precede":conflicts}
        remaining = deadline-monotonic()
        if remaining <= 0:
            raise TimeoutError("Study reconstruction review expired.")
        document, reply, receipt = await owner.review_study_decisions(ctx, packet, remaining)
        unchanged()
        if attempts and any(receipt[k] != attempts[0]["delivery"][k] for k in ("provider","endpoint","model")):
            raise ValueError("Study revision changed provider during review.")
        effective = document
        if order_only:
            if set(document["moves"]) != set(differences):
                raise ValueError("Precedence repair must address exactly the mismatched owners.")
            outbound = {}
            for source, moves in document["moves"].items():
                ports = list(differences[source]["current"])
                for move in moves:
                    earlier, later = move["move"], move["before"]
                    if earlier == later or earlier not in ports or later not in ports:
                        raise ValueError("Precedence edits may move only two distinct existing ports.")
                    ports.remove(earlier)
                    ports.insert(ports.index(later), earlier)
                outbound[source] = ports
            effective = {"outbound":outbound, "rationale":document["rationale"]}
        candidate = apply_decisions(candidate, effective, scope, differences)
        remaining_diff = contract_difference(candidate.graph_edit, native)
        attempts.append({"delivery":receipt, "packet_digest":fingerprint(packet), "reply_digest":fingerprint(document),
                         "prior_findings":differences, "remaining":remaining_diff, "program_digest":fingerprint(candidate.graph_edit.model_dump(exclude_none=True))})
        if not remaining_diff:
            break
    candidate = candidate.model_copy(update={"steps":representative_steps(candidate.graph_edit, science, scope["roles"])})
    result = ExperimentRouteProposal(candidate, attempts[-1]["packet_digest"], sha256(reply.text.encode()).hexdigest(),
                                     fingerprint(document), receipt, receipt["model"])
    audit = {"study_id":study["study_id"], "science_base_digest":before, "base_digest":graph_config_digest(native),
             "source_graph_sha256":study["replay_choice"]["source_graph"]["sha256"], "attempts":attempts,
             "all_ports_in_order":not remaining_diff, "reference_nodes":len(native.nodes), "reference_edges":len(native.edges)}
    return result, audit
