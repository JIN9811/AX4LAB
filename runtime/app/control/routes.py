"""Resolve graph routes, stage labels and planning tail agents."""

from __future__ import annotations

import json
from typing import Any
from graphs import load_graph_config
from orchestrator.state import Stage


class PlanningRoutes:
    def _active_graph_config_for_labels(self):
        """Compatibility wrapper for label lookups."""
        return self._active_graph_config()

    def _active_graph_config(self):
        """Load the active runtime graph config used by Live GUI planning."""
        path = self._active_graph_config_path or self._paths.runtime_root / "graphs/configs/atr_closed_loop.yaml"
        try:
            return load_graph_config(path)
        except Exception:
            return None

    def _graph_node_for_stage(self, stage: Stage):
        """Return the graph node bound to a runtime stage, if present."""
        config = self._active_graph_config()
        if config is None:
            return None
        for node in config.nodes:
            if node.stage == stage.value:
                return node
        return None

    def _module_runtime_for_stage(self, stage: Stage, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """Return compact module runtime metadata for Live GUI messages."""
        payload = payload if isinstance(payload, dict) else {}
        module_runtime = payload.get("module_runtime") if isinstance(payload.get("module_runtime"), dict) else {}
        node = self._graph_node_for_stage(stage)
        if node is None:
            return {
                **module_runtime,
                "module_id": stage.value,
                "graph_module_id": str(module_runtime.get("module_id") or ""),
                "stage": stage.value,
                "handler": "",
                "label": self._planning_stage_role(stage, module_runtime),
            }
        original_module_id = str(module_runtime.get("module_id") or getattr(node, "module_id", "") or "")
        return {
            **module_runtime,
            "module_id": getattr(node, "id", stage.value) or stage.value,
            "graph_module_id": original_module_id,
            "stage": stage.value,
            "handler": getattr(node, "handler", "") or "",
            "label": getattr(node, "label", "") or stage.value,
            "kind": getattr(node, "kind", "") or "",
        }

    def _next_configured_stage_after(self, stage: Stage, *, fallback: Stage | None = None) -> Stage | None:
        """Resolve the next stage from the active graph transitions."""
        config = self._active_graph_config()
        if config is not None:
            try:
                return Stage(config.next_stage(stage.value, state_metadata=self._state.run_metadata))
            except ValueError:
                return fallback
        return fallback

    def _active_graph_stage_sequence(
        self,
        start: Stage,
        *,
        stop_at: Stage | None = None,
        include_start: bool = True,
        max_steps: int = 64,
    ) -> list[Stage]:
        """Follow active graph transitions and return a bounded stage sequence."""
        config = self._active_graph_config()
        if config is None:
            fallback = [
                Stage.DESIGN,
                Stage.SPECIMEN,
                Stage.VISION,
                Stage.MANIPULATION,
                Stage.EQUIPMENT,
                Stage.ANALYSIS,
                Stage.KNOWLEDGE,
                Stage.BO,
                Stage.GUARDIAN,
            ]
            if start in fallback:
                fallback = fallback[fallback.index(start):]
            if stop_at in fallback:
                fallback = fallback[: fallback.index(stop_at) + 1]
            return fallback if include_start else fallback[1:]

        sequence: list[Stage] = []
        current = start
        visited_edges: set[tuple[str, str]] = set()
        for index in range(max_steps):
            if include_start or index > 0:
                sequence.append(current)
            if stop_at is not None and current == stop_at:
                break
            if current in {Stage.COMPLETE, Stage.ERROR}:
                break
            try:
                next_stage = Stage(config.next_stage(current.value))
            except ValueError:
                break
            edge = (current.value, next_stage.value)
            if edge in visited_edges:
                break
            visited_edges.add(edge)
            current = next_stage
        return sequence

    def _active_graph_stage_route_text(self, start: Stage, *, stop_at: Stage | None = None) -> str:
        """Return a user-facing route string from the active graph config."""
        stages = self._active_graph_stage_sequence(start, stop_at=stop_at, include_start=True)
        if not stages:
            stages = [start]
        return " -> ".join(self._planning_stage_label(stage) for stage in stages)

    def _planning_tail_start_stage(self) -> Stage | None:
        """Return the configured stage after Specimen for Live GUI planning tail."""
        return self._next_configured_stage_after(Stage.SPECIMEN, fallback=Stage.VISION)

    def _planning_tail_stages(self, start: Stage) -> set[Stage]:
        """Return active graph stages handled by the post-Specimen planning tail."""
        config = self._active_graph_config()
        # Message eligibility is not a prediction of the next default edge.
        # Conditional/revisited nodes (e.g. manipulation and clear) emit their
        # own execution events and must remain visible when they actually run.
        stages = ([Stage(node.stage) for node in config.nodes if node.stage in Stage._value2member_map_]
                  if config is not None else
                  self._active_graph_stage_sequence(start, stop_at=Stage.GUARDIAN, include_start=True))
        return {stage for stage in stages if stage not in {Stage.IDLE, Stage.DESIGN, Stage.SPECIMEN, Stage.COMPLETE, Stage.ERROR}}

    def _planning_stage_label(self, stage: Stage, module_runtime: dict[str, Any] | None = None) -> str:
        """Resolve a user-facing stage label from module/graph config, then fallback to display text."""
        module_runtime = module_runtime if isinstance(module_runtime, dict) else {}
        label = str(module_runtime.get("label") or "").strip()
        if label:
            return label
        config = self._active_graph_config_for_labels()
        if config is not None:
            for node in config.nodes:
                if node.stage == stage.value and node.label:
                    return node.label
        return {
            Stage.VISION: "Vision Agent",
            Stage.MANIPULATION: "Manipulation Agent",
            Stage.EQUIPMENT: "Lab Equipment Agent",
            Stage.ANALYSIS: "Analysis Agent",
            Stage.KNOWLEDGE: "Knowledge Agent",
            Stage.BO: "BO Agent",
            Stage.GUARDIAN: "Guardian Agent",
        }.get(stage, stage.value)

    @staticmethod
    def _planning_agent_from_payload(payload: dict[str, Any]) -> str:
        """Resolve event agent identity from runtime event/module config only."""
        agent = str(payload.get("agent") or "").strip()
        if agent:
            return agent
        module_runtime = payload.get("module_runtime") if isinstance(payload.get("module_runtime"), dict) else {}
        for key in ("effective_handler", "handler"):
            handler = str(module_runtime.get(key) or "").strip()
            if handler.startswith("agent."):
                return handler.removeprefix("agent.")
        return ""

    def _planning_stage_handoff_text(self, previous: str, stage: Stage, module_runtime: dict[str, Any] | None = None) -> str:
        return f"SYSTEM_EVENT: HANDOFF\nfrom={previous}\nto={self._planning_stage_label(stage, module_runtime)}\nstatus=started"

    def _format_planning_stage_message(self, stage: Stage, data: dict[str, Any], summary: str) -> str:
        if stage == Stage.VISION:
            placement = data.get("vision_operator_intervention") or {}
            if placement.get("checkpoint") == "existing_specimen" and placement.get("status") == "waiting_for_specimen":
                return (f"{placement['printer_profile_id']} ({placement['station']}) · 작업 {placement['print_job_id']}\n"
                        f"장비가 멈춘 것을 확인하고 시편 {placement['specimen_id']}을(를) 베드의 픽업 위치에 놓으세요. "
                        "작업 영역에서 손을 뺀 뒤 Vision 화면에서 배치를 확인하세요. 확인 후 로봇이 움직일 수 있습니다.")
            observation = data.get("observation") if isinstance(data.get("observation"), dict) else {}
            report = data.get("vision_report") if isinstance(data.get("vision_report"), dict) else observation.get("vision_report", {}) if isinstance(observation.get("vision_report"), dict) else {}
            packet = data.get("vision_signal") if isinstance(data.get("vision_signal"), dict) else observation.get("vision_signal", {}) if isinstance(observation.get("vision_signal"), dict) else {}
            readiness = observation.get("transfer_readiness") if isinstance(observation.get("transfer_readiness"), dict) else {}
            camera = report.get("camera_source") if isinstance(report.get("camera_source"), dict) else {}
            zones = report.get("scene_map") if isinstance(report.get("scene_map"), dict) else report.get("zones", {}) if isinstance(report.get("zones"), dict) else {}
            signals = report.get("signal_board") if isinstance(report.get("signal_board"), list) else report.get("agent_signals", []) if isinstance(report.get("agent_signals"), list) else []
            pickup = next((signal for signal in signals if isinstance(signal, dict) and signal.get("signal") == "pickup_ready"), {})
            zone_summary = ", ".join(
                f"{zone_id}={zone.get('state') or ('present' if zone.get('specimen_present') else 'unknown')}"
                for zone_id, zone in list(zones.items())[:4]
                if isinstance(zone, dict)
            )
            artifacts = report.get("artifacts") if isinstance(report.get("artifacts"), dict) else {}
            return (
                "Vision Agent가 lab perception signal을 발행했습니다.\n\n"
                f"- task: {self._runtime_value(report.get('task') or 'post_ejection_basket_check')}\n"
                f"- camera: {self._runtime_value(camera.get('camera_key') or observation.get('camera_key'))} / {self._runtime_value(camera.get('source') or observation.get('source'))}\n"
                f"- zone_state: {self._runtime_value(zone_summary or 'not recorded')}\n"
                f"- pickup_ready: {self._runtime_value(pickup.get('status') or readiness.get('ready'))}, confidence={self._runtime_value(pickup.get('confidence') or readiness.get('pose_confidence'))}\n"
                f"- expires_at: {self._runtime_value(pickup.get('expires_at') or packet.get('expires_at'))}\n"
                f"- anomaly: {self._runtime_value(observation.get('anomaly'))}\n"
                f"- evidence: {self._runtime_value(artifacts.get('annotated_frame_path') or artifacts.get('detection_json_path'))}"
            )
        if stage == Stage.MANIPULATION:
            manipulation = data.get("manipulation") if isinstance(data.get("manipulation"), dict) else {}
            transfer = manipulation.get("transfer_task") if isinstance(manipulation.get("transfer_task"), dict) else {}
            return (
                "Manipulation Agent가 3DP 출력물 이송 단계를 실행했습니다.\n\n"
                f"- strategy: {self._runtime_value(manipulation.get('strategy'))}\n"
                f"- status: {self._runtime_value(manipulation.get('status'))}\n"
                f"- completion_status: {self._runtime_value(manipulation.get('completion_status'))}\n"
                f"- source -> target: {self._runtime_value(transfer.get('source'))} -> {self._runtime_value(transfer.get('target'))}\n"
                f"- grasp_score: {self._runtime_value(manipulation.get('grasp_score'))}"
            )
        if stage == Stage.EQUIPMENT:
            equipment = data.get("equipment_result") if isinstance(data.get("equipment_result"), dict) else {}
            handoff = data.get("equipment_handoff") if isinstance(data.get("equipment_handoff"), dict) else {}
            report = data.get("equipment_report") if isinstance(data.get("equipment_report"), dict) else {}
            cross = report.get("cross_checks") if isinstance(report.get("cross_checks"), dict) else equipment.get("cross_checks", {}) if isinstance(equipment.get("cross_checks"), dict) else {}
            vision_cross = report.get("vision_cross_checks") if isinstance(report.get("vision_cross_checks"), dict) else equipment.get("vision_cross_checks", {}) if isinstance(equipment.get("vision_cross_checks"), dict) else {}
            vision_blocking = vision_cross.get("blocking_reasons") if isinstance(vision_cross.get("blocking_reasons"), list) else []
            data_acq = report.get("data_acquisition") if isinstance(report.get("data_acquisition"), dict) else equipment.get("data_acquisition", {}) if isinstance(equipment.get("data_acquisition"), dict) else {}
            decision = report.get("decision") if isinstance(report.get("decision"), dict) else {}
            return (
                "Lab Equipment Agent가 UTM 장비 제어/검증 단계를 실행했습니다.\n\n"
                f"- tool: {self._runtime_value(equipment.get('tool'))}\n"
                f"- status: {self._runtime_value(equipment.get('status'))}\n"
                f"- program_id: {self._runtime_value(equipment.get('program_id'))}\n"
                f"- handoff: {self._runtime_value(handoff.get('status'))}\n"
                f"- screen/physical/data: {self._runtime_value(cross.get('screen_started'))} / {self._runtime_value(cross.get('physical_motion_started'))} / {self._runtime_value(cross.get('data_parse_probe_ok'))}\n"
                f"- vision_gate: {self._runtime_value(vision_cross.get('all_required_ok'))}, blocking={self._runtime_value(vision_blocking)}\n"
                f"- result_file: {self._runtime_value(data_acq.get('linux_path') or handoff.get('result_file'))}\n"
                f"- rows: {self._runtime_value(data_acq.get('row_count_probe'))}, columns: {self._runtime_value(data_acq.get('columns_probe'))}\n"
                f"- failure_code: {self._runtime_value(decision.get('failure_code') or equipment.get('failure_code'))}\n"
                "적용 중인 단계:\n"
                + "\n".join(self._runtime_step_lines(equipment.get("step_trace")))
            )
        if stage == Stage.ANALYSIS:
            analysis = data.get("analysis") if isinstance(data.get("analysis"), dict) else {}
            from utils.utm_summary import measurement_lines
            metrics = analysis.get("utm_metrics") or {}
            observation = data.get("bo_observation") or analysis.get("bo_observation") or {}
            if not isinstance(observation, dict):
                observation = {}
            metric = observation.get("metric_name") or "objective"
            unit = observation.get("unit") or ""
            score = observation.get("objective_score", analysis.get("objective_score"))
            admissible = observation.get("ok_for_bo", (analysis.get("quality_gate") or {}).get("ok_for_bo"))
            return (
                "Analysis Agent completed measurement processing and evidence review.\n\n"
                f"- {metric}{f' ({unit})' if unit else ''}: {self._runtime_value(score)}\n"
                + measurement_lines(metrics, analysis.get("quality_gate"))
                + f"- BO admissible: {self._runtime_value(admissible)}"
            )
        if stage == Stage.KNOWLEDGE:
            knowledge = data.get("knowledge") if isinstance(data.get("knowledge"), dict) else {}
            context = knowledge.get("knowledge_context") if isinstance(knowledge.get("knowledge_context"), dict) else {}
            evidence_quality = context.get("evidence_quality") if isinstance(context.get("evidence_quality"), dict) else {}
            proposal = knowledge.get("evolution_proposal") if isinstance(knowledge.get("evolution_proposal"), dict) else {}
            packs = proposal.get("evidence_packs") if isinstance(proposal.get("evidence_packs"), list) else []
            top_pack = packs[0] if packs and isinstance(packs[0], dict) else {}
            return (
                "Knowledge Agent가 연구 기억과 improvement evidence pack을 갱신했습니다.\n\n"
                f"- retrieval_coverage: {self._runtime_value(knowledge.get('retrieval_coverage'))}\n"
                f"- memory_summary: {self._runtime_value(knowledge.get('memory_summary'))}\n"
                f"- agent_performance_records: {self._runtime_value(knowledge.get('agent_performance_count'))}\n"
                f"- failure/success_patterns: {self._runtime_value(knowledge.get('failure_pattern_count'))} / {self._runtime_value(knowledge.get('success_pattern_count'))}\n"
                f"- evolution_evidence_packs: {self._runtime_value(knowledge.get('evolution_pack_count'))}\n"
                f"- artifact_link_coverage: {self._runtime_value(evidence_quality.get('artifact_link_coverage'))}\n"
                f"- top_evolution_target: {self._runtime_value(top_pack.get('target_id'))} ({self._runtime_value(top_pack.get('target_type'))})"
            )
        if stage == Stage.GUARDIAN:
            guardian = data.get("guardian") if isinstance(data.get("guardian"), dict) else {}
            decision = str(guardian.get("decision") or "missing")
            action = str(guardian.get("action", "")).strip()
            reason = str(guardian.get("reason", "")).strip()
            return (
                "Guardian Agent 검증 결과:\n\n"
                f"- decision: {decision}\n"
                f"- action: {action or 'continue'}\n"
                f"- reason: {reason or 'n/a'}\n"
                f"- design_validation: {json.dumps(guardian.get('design_validation', {}), ensure_ascii=False)}\n"
                f"- health_validation: {json.dumps(guardian.get('health_validation', {}), ensure_ascii=False)}\n"
                f"- consistency: {json.dumps(guardian.get('consistency', {}), ensure_ascii=False)}"
            )
        return summary

    def _format_planning_bo_message(self, data: dict[str, Any]) -> str:
        bo_result = data.get("bo_result") if isinstance(data.get("bo_result"), dict) else {}
        if (bo_result.get("decision") or {}).get("assessment") == "catalog_measurements":
            current = bo_result["catalog_observation"]
            count = bo_result["observation_integrity"]["accepted_count"]
            best = bo_result["best_observation"]
            following = ("계획한 시편의 측정을 마쳤습니다." if count == bo_result["budget"] else
                         "회수 확인 후 계획된 시편을 이어서 시험합니다.")
            return (f"형상 비교 {count}/{bo_result['budget']} · {current['ordinal']}번 {current['geometry_type']} "
                    f"{current['metric_name']} {current['score']} {current['unit']}\n"
                    f"현재 최적값은 {best['ordinal']}번 {best['geometry_type']}의 "
                    f"{best['score']} {best['unit']}입니다. {following}")
        if bo_result.get("optimization_phase") == "awaiting_observations":
            decision = bo_result["decision"]
            return (f"측정 결과를 기록했습니다. 시험 대기 시편은 {', '.join(decision['pending_specimens'])}입니다. "
                    "배정된 시편을 시험한 뒤 다음 설계 또는 최종 보고를 진행합니다.")
        if bo_result.get("optimization_phase") == "final_report":
            if (bo_result.get("decision") or {}).get("assessment") == "measurement_only":
                measured = bo_result["best_observation"]
                return (f"기존 시편 최종 평가 · {measured['metric_name']} "
                        f"{measured['score']} {measured['unit']}\n"
                        "실측값과 원본 출처를 저장했습니다. 계획에 따라 최적화와 새 후보 생성은 하지 않습니다.")
            count = (bo_result.get("model") or {}).get("observation_count", 0)
            return (f"BO 최종 평가 완료 · {bo_result.get('budget')}회차\n\n"
                    f"- 최종 GP 관측 수: {count}\n"
                    "- 다음 후보를 생성하지 않고 최종 평가 결과를 저장했습니다.\n"
                    "- Guardian 최종 검토 후 런을 종료합니다.")
        recommendation = bo_result.get("recommendation") if isinstance(bo_result.get("recommendation"), dict) else {}
        knowledge = bo_result.get("knowledge_context") if isinstance(bo_result.get("knowledge_context"), dict) else {}
        reasoning = bo_result.get("reasoning") if isinstance(bo_result.get("reasoning"), dict) else {}
        prior_summary = bo_result.get("prior_summary") if isinstance(bo_result.get("prior_summary"), dict) else {}
        if str(bo_result.get("optimization_phase") or "") == "initial_design":
            initial = bo_result.get("initial_design") if isinstance(bo_result.get("initial_design"), dict) else {}
            completed = self._runtime_value(initial.get("completed"))
            target = self._runtime_value(initial.get("target"))
            next_index = self._runtime_value(initial.get("next_index"))
            return (
                "BO Agent가 Latin Hypercube initial design의 다음 미관측 설계점을 선택했습니다.\n\n"
                f"- phase: initial_design / backend={self._runtime_value(bo_result.get('backend_active'))}\n"
                f"- LHS progress: {completed}/{target}\n"
                f"- next LHS point: {next_index}/{target}\n"
                f"- acquisition: inactive until LHS {target}/{target}\n"
                f"- priors: measured={self._runtime_value(prior_summary.get('measured_count'))}, failed={self._runtime_value(prior_summary.get('failed_count'))}\n"
                f"- recommended_candidate: {self._runtime_value(recommendation.get('candidate_id'))}\n"
                f"- why: {self._runtime_value(recommendation.get('why_this_candidate') or recommendation.get('reason'))}\n"
                f"- recommended_parameters: {json.dumps(recommendation.get('parameters', {}), ensure_ascii=False)}"
            )
        return (
            "BO Agent가 측정 evidence, Knowledge memory, acquisition score, reasoning preference를 결합해 다음 설계 후보를 추천했습니다.\n\n"
            f"- strategy: {self._runtime_value(bo_result.get('strategy'))} / benchmark={self._runtime_value(bo_result.get('benchmark_strategy'))}\n"
            f"- acquisition: {self._runtime_value(bo_result.get('acquisition'))}\n"
            f"- priors: measured={self._runtime_value(prior_summary.get('measured_count'))}, failed={self._runtime_value(prior_summary.get('failed_count'))}\n"
            f"- recommended_candidate: {self._runtime_value(recommendation.get('candidate_id'))}\n"
            f"- combined_score: {self._runtime_value(recommendation.get('combined_score'))}\n"
            f"- why: {self._runtime_value(recommendation.get('why_this_candidate') or recommendation.get('reason'))}\n"
            f"- recommended_parameters: {json.dumps(recommendation.get('parameters', {}), ensure_ascii=False)}\n"
            f"- reasoning_summary: {self._runtime_value(reasoning.get('operator_summary'))}\n"
            f"- knowledge_coverage: {self._runtime_value(knowledge.get('retrieval_coverage'))}"
        )
