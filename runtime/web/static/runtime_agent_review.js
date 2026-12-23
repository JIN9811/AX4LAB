/* Locate agent-authored edits on the registered Main System contract without changing it. */
(() => {
  "use strict";

  function requireMatch(ok) {
    if (!ok) throw new Error("The reviewed graph does not match the agent’s edits.");
  }

  const roles = new Set(["entry", "guard", "success", "failure", "capability"]);

  function validateReceipt(receipt) {
    const held = receipt?.compilation_status === "held";
    const proposal = held ? receipt.uncompiled_graph : receipt?.authored_graph;
    requireMatch(receipt?.stale === false && /^[a-f0-9]{64}$/.test(receipt.draft_digest)
      && receipt.author_agent && proposal?.execution_enabled === false
      && (held ? (!receipt.authored_graph && !proposal.compiler && proposal.schema_version === "agent_route_uncompiled.v1"
                  && /^[a-f0-9]{64}$/.test(proposal.program_digest) && Array.isArray(receipt.holds) && receipt.holds.length)
               : (!receipt.uncompiled_graph && [undefined, "compiled"].includes(receipt.compilation_status)
                  && proposal.compiler === "langgraph.StateGraph" && proposal.schema_version === "agent_route_preview.v1"))
      && typeof proposal.title === "string"
      && Array.isArray(proposal.nodes) && proposal.nodes.length
      && Array.isArray(proposal.edges) && Array.isArray(proposal.itinerary) && proposal.itinerary.length
      && Array.isArray(receipt.actions) && receipt.actions.length > 0 && receipt.actions.length <= 96);

    const byStage = new Map(), fixed = new Map(), available = new Set();
    for (const node of proposal.nodes) {
      requireMatch(typeof node?.id === "string" && node.id.trim() && !Object.hasOwn(Object.prototype, node.id)
        && !byStage.has(node.id) && roles.has(node.role));
      byStage.set(node.id, node);
      if (node.role !== "capability") {
        requireMatch(!fixed.has(node.role));
        fixed.set(node.role, node.id);
        available.add(node.id);
      }
    }

    let edgeIndex = 0;
    const defaults = new Set(), links = new Set(), endpoints = new Set();
    const decisions = new Set(), requestedPairs = new Set();
    for (const action of receipt.actions) {
      if (action?.op === "add_node") {
        const node = byStage.get(action.stage);
        requireMatch(node?.role === "capability" && !available.has(node.id)
          && typeof action.purpose === "string" && action.purpose === node.purpose);
        available.add(node.id);
        continue;
      }
      const edge = proposal.edges[edgeIndex++];
      requireMatch(action?.op === "connect" && edge && edge.source === action.source && edge.target === action.target
        && (held ? byStage.has(edge.source) && byStage.has(edge.target) : available.has(edge.source) && available.has(edge.target))
        && typeof edge.reason === "string"
        && edge.reason === action.reason && (edge.when ?? null) === (action.when ?? null)
        && (edge.default_route ?? null) === (action.default_route ?? null)
        && (edge.default_route == null || typeof edge.default_route === "boolean"));
      const predicate = edge.when ?? null;
      const isDefault = edge.default_route ?? (predicate === null);
      const key = JSON.stringify([edge.source, edge.target]);
      if (held) {
        // A held review may have competing branches. Preserve all drawable connections in author order.
        requireMatch(predicate === null || predicate === "requested" || (typeof predicate === "string"
          && predicate.length <= 160 && /^[a-z][a-z0-9_.-]{0,63}:[a-z][a-z0-9_.-]{0,95}$/.test(predicate)));
        continue;
      }
      requireMatch(!requestedPairs.has(key));
      if (predicate === "requested") {
        requireMatch(!isDefault && !links.has(key));
        requestedPairs.add(key);
      } else if (predicate !== null) {
        requireMatch(typeof predicate === "string" && predicate.length <= 160
          && /^[a-z][a-z0-9_.-]{0,63}:[a-z][a-z0-9_.-]{0,95}$/.test(predicate));
        const decision = JSON.stringify([edge.source, predicate]);
        requireMatch(!decisions.has(decision));
        decisions.add(decision);
      } else {
        requireMatch(isDefault);
      }
      links.add(key);
      endpoints.add(edge.source);
      endpoints.add(edge.target);
      if (isDefault) {
        requireMatch(!defaults.has(edge.source));
        defaults.add(edge.source);
      }
    }
    const itinerary = proposal.itinerary;
    requireMatch(edgeIndex === proposal.edges.length && available.size === byStage.size);
    if (held) {
      requireMatch(itinerary.length <= 32 && itinerary.every(stage => byStage.has(stage)));
      return;
    }
    requireMatch(endpoints.size === byStage.size
      && itinerary[0] === fixed.get("entry") && itinerary.at(-1) === fixed.get("success")
      && itinerary.includes(fixed.get("guard")) && itinerary.every((stage, i) =>
        byStage.has(stage) && (!i || links.has(JSON.stringify([itinerary[i - 1], stage])))));

  }

  function stageNodes(graph) {
    const nodes = new Map(), ambiguous = new Set(), stages = new Map();
    for (const node of graph.nodes) {
      if (nodes.has(node.id)) ambiguous.add(node.id);
      nodes.set(node.id, node);
    }
    const mapped = new Set();
    for (const [stage, id] of Object.entries(graph.stage_dispatch)) {
      if (mapped.has(id)) ambiguous.add(id);
      mapped.add(id);
      const node = nodes.get(id);
      if (node && (node.stage == null || node.stage === stage)) stages.set(stage, id);
    }
    for (const [stage, id] of stages) if (ambiguous.has(id)) stages.delete(stage);
    return stages;
  }

  function matchesConnection(edge, action, from, to, graph) {
    const meta = edge.metadata;
    if (meta?.runtime_edge !== "logical_transition" || edge.source !== from || edge.target !== to
        || (meta.from_stage || edge.source) !== action.source || (meta.to_stage || edge.target) !== action.target
        || (meta.default_transition != null && typeof meta.default_transition !== "boolean")) return false;
    const labels = [meta.condition, meta.transition_condition, edge.condition].filter(v => v != null && v !== "");
    const plain = ["", "default", "continue", "always"].includes(labels[0] || "");
    const fallback = graph.transitions[action.source] === action.target && (meta.default_transition === true || plain);
    if (fallback !== (action.default_route ?? (action.when == null))) return false;
    // A key/value guard is the runtime predicate, even if the edge also has a shorter display label.
    if (meta.condition_key != null || meta.condition_value != null) {
      return typeof meta.condition_key === "string" && typeof meta.condition_value === "string"
        && action.when === meta.condition_key + ":" + meta.condition_value;
    }
    return labels.every(label => label === labels[0]) && (plain ? null : labels[0]) === (action.when ?? null);
  }

  function bindContract(receipt, graph, loadedDigest) {
    validateReceipt(receipt);
    const ref = receipt.review_contract;
    requireMatch(ref && graph && typeof graph.id === "string" && graph.id && typeof graph.version === "string"
      && ref.graph_id === graph.id && ref.version === graph.version && ref.draft_digest === receipt.draft_digest
      && /^[a-f0-9]{64}$/.test(loadedDigest) && loadedDigest === ref.base_digest
      && Array.isArray(graph.nodes) && Array.isArray(graph.edges) && graph.stage_dispatch && graph.transitions);
    const stages = stageNodes(graph);
    const actions = receipt.actions.map((action, index) => {
      const names = action.op === "add_node" ? [action.stage] : [action.source, action.target];
      const nodeIds = names.map(stage => stages.get(stage)).filter(id => id != null);
      let reason = "Linked to a registered stage", edgeIndex = null, status = "registered";
      if (nodeIds.length !== names.length) {
        status = "proposal_only";
        reason = "No unique matching stage";
      } else if (action.op === "connect") {
        // Structural correspondence is narrower than matching endpoints. Never use an overlay
        // or an unrelated conditional edge as evidence that a proposed transition is registered.
        const matches = [];
        graph.edges.forEach((edge, i) => {
          if (matchesConnection(edge, action, nodeIds[0], nodeIds[1], graph)) matches.push(i);
        });
        if (matches.length === 1) {
          edgeIndex = matches[0];
          reason = "Route and branch condition match";
        } else {
          status = "proposal_only";
          reason = matches.length ? "Multiple registered connections match" : "No registered route matches this branch condition";
        }
      }
      return {index, status, node_ids:nodeIds, edge_index:edgeIndex, reason, action:{...action}};
    });
    const byId = new Map(graph.nodes.map(node => [node.id, node.position]));
    const positions = new Map();
    for (const [stage, id] of stages) {
      const point = byId.get(id);
      if (point && Number.isFinite(point.x) && Number.isFinite(point.y) && point.x >= 0 && point.y >= 0)
        positions.set(stage, {x:point.x, y:point.y});
    }
    const registered = actions.filter(a => a.status === "registered").length;
    const whole = ref.whole_study_match;
    if (whole) {
      const ports = actions.filter(row => row.action.op === "connect");
      requireMatch(receipt.compilation_status === "compiled" && registered === actions.length
        && whole.program_digest === receipt.authored_graph.program_digest
        && new Set(ports.map(row => row.edge_index)).size === ports.length && ports.length === whole.logical_edges
        && graph.nodes.length === whole.native_nodes && graph.edges.length === whole.native_edges);
    }
    return {wholeStudy: whole || null, identity:{graph_id:ref.graph_id, version:ref.version, base_digest:ref.base_digest, draft_digest:ref.draft_digest},
      positions, program_digest:(receipt.authored_graph || receipt.uncompiled_graph).program_digest,
      actions, registered_count:registered, proposal_only_count:actions.length - registered};
  }

  // Only a sealed action can introduce a capability. Framework boundaries become
  // visible on first use, since they are implicit in the authored program.
  function scratchPrefix(proposal, actions, count, position, binding, geometry) {
    const definitions = new Map(proposal.nodes.map(node => [node.id, node]));
    const nodes = new Map(), edges = [], transitions = Object.create(null);
    const anchors = binding?.positions instanceof Map && binding.program_digest === proposal.program_digest && geometry
      ? new Map([...binding.positions].filter(([stage]) => definitions.has(stage))) : new Map();
    // Reserve future anchors before replay so an early proposal-only stage never moves at a later step.
    const occupied = [...anchors.values()];
    function nextPosition(id) {
      if (anchors.has(id)) return {...anchors.get(id)};
      const point = {...position(nodes.size)};
      if (anchors.size) {
        const {nodeWidth, nodeHeight} = geometry;
        for (const other of occupied.slice().sort((a,b) => a.y - b.y)) {
          if (Math.abs(point.x - other.x) < nodeWidth && Math.abs(point.y - other.y) < nodeHeight)
            point.y = other.y + nodeHeight + (geometry.collisionGapY || 0);
        }
        occupied.push(point);
      }
      return point;
    }
    function place(id) {
      if (nodes.has(id)) return;
      const def = definitions.get(id);
      if (!def) return;
      nodes.set(id, {id, stage:id, label:id, kind:def.role, description:def.purpose || def.role,
        position:nextPosition(id), metadata:{authored_role:def.role}});
    }
    for (const [index, action] of actions.slice(0, count).entries()) {
      if (action.op === "add_node") {
        place(action.stage);
        continue;
      }
      for (const id of [action.source, action.target]) {
        if (definitions.get(id)?.role !== "capability") place(id);
      }
      if (!nodes.has(action.source) || !nodes.has(action.target)) continue;
      const isDefault = action.default_route ?? !action.when;
      edges.push({source:action.source, target:action.target, condition:action.when || "",
        label:action.reason, metadata:{runtime_edge:"logical_transition", default_transition:isDefault, authored_index:index}});
      if (isDefault) transitions[action.source] = action.target;
    }
    const values = [...nodes.values()];
    return {name:proposal.title, nodes:values, edges, transitions,
      stage_dispatch:Object.fromEntries(values.map(node => [node.id, node.id])),
      entry_node:values.find(node => node.kind === "entry")?.id || "",
      finish_nodes:values.filter(node => ["success","failure"].includes(node.kind)).map(node => node.id),
      metadata:{authored_scratch:true, execution_enabled:false}};
  }

  const api = Object.freeze({bindContract, scratchPrefix});
  if (typeof module === "object" && module.exports) module.exports = api;
  else window.RuntimeAgentReview = api;
})();
