"""Project specimen progress and handle printer selection."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from typing import Any
from app import session_context_window
from orchestrator.langgraph_runtime import compact_runtime_payload, trim_runtime_memory
from orchestrator.state import Stage
from utils.active_cam_artifact import apply_active_cam_artifact_update
from utils.manipulation_execution import sync_manipulation_execution_status
from utils.specimen_execution import sync_specimen_execution_status, confirm_printer_pickup, retains_part_on_bed, merge_printer_evidence
from utils.utm_completion_artifact import apply_utm_completion_artifact_update
from utils.test_mode_execution_profiles import TestModeExecutionProfileStore
from app.planning_display import PLANNING_RESUME_CONTEXT_KEY
from app.control.design_inputs import DesignInputs


class SpecimenPlanning:
    def _format_specimen_runtime_message(
        self,
        experiment_spec: dict[str, Any],
        specimen_payload: dict[str, Any],
    ) -> str:
        if experiment_spec.get("existing_specimen") is True:
            receipt = specimen_payload.get("printer_completion_wait") or {}
            if not (receipt.get("existing_specimen") is True and receipt.get("status") == "complete"
                    and specimen_payload.get("printer_completion_verified") is True):
                return "미출력 하강 완료가 확인되지 않았습니다."
            return (f"{receipt['printer_profile_id']} · 작업 {receipt['task_id']} · 시편 {receipt['specimen_id']}\n"
                    "가열, 출력, 자동 배출 없이 베드 하강을 완료했습니다. "
                    "이송 작업의 손목 카메라로 픽업 위치를 관측합니다.")
        tool_result = specimen_payload.get("tool_result") if isinstance(specimen_payload.get("tool_result"), dict) else {}
        settings = specimen_payload.get("slicer_settings") if isinstance(specimen_payload.get("slicer_settings"), dict) else {}
        if not settings and isinstance(tool_result.get("slicer_settings"), dict):
            settings = tool_result["slicer_settings"]
        slicer_result = specimen_payload.get("slicer_result") if isinstance(specimen_payload.get("slicer_result"), dict) else {}
        if not slicer_result and isinstance(tool_result.get("slicer_result"), dict):
            slicer_result = tool_result["slicer_result"]
        gcode_validation = specimen_payload.get("gcode_validation") if isinstance(specimen_payload.get("gcode_validation"), dict) else {}
        printer = specimen_payload.get("printer") if isinstance(specimen_payload.get("printer"), dict) else {}
        printer_transport = specimen_payload.get("printer_transport") if isinstance(specimen_payload.get("printer_transport"), dict) else {}
        print_result = specimen_payload.get("print_result") if isinstance(specimen_payload.get("print_result"), dict) else {}
        upload_result = print_result.get("upload") if isinstance(print_result.get("upload"), dict) else {}
        start_result = print_result.get("start") if isinstance(print_result.get("start"), dict) else {}
        ejection_result = specimen_payload.get("ejection_result") if isinstance(specimen_payload.get("ejection_result"), dict) else {}
        selected_printer = (
            tool_result.get("selected_printer")
            if isinstance(tool_result.get("selected_printer"), dict)
            else specimen_payload.get("selected_printer")
            if isinstance(specimen_payload.get("selected_printer"), dict)
            else {}
        )
        provider = (
            printer.get("provider")
            or tool_result.get("provider")
            or selected_printer.get("provider")
            or experiment_spec.get("printer_provider")
            or "selected_bridge"
        )
        printer_label = (
            selected_printer.get("label")
            or experiment_spec.get("printer_model")
            or settings.get("printer_model")
            or provider
        )
        storage_status = self._printer_storage_summary(printer.get("storage"), printer_transport.get("storage"))

        lines = [
            "Specimen Making Agent가 선택된 3DP bridge 실행 준비를 완료했습니다.",
            "",
            "STL 형상 확인은 Design Agent artifact에서 처리하고, 이 단계는 슬라이싱 설정과 프린터 bridge 진행 상태를 표시합니다.",
            "",
            "Slicer / artifact 적용 설정값:",
            f"- specimen_id: {self._runtime_value(specimen_payload.get('specimen_id', experiment_spec.get('specimen_id')))}",
            f"- selected_printer: {self._runtime_value(printer_label)}",
            f"- provider: {self._runtime_value(provider)}",
            f"- printer_profile: {self._runtime_value(settings.get('printer_profile') or experiment_spec.get('printer_profile'))}",
            f"- material: {self._runtime_value(settings.get('material') or experiment_spec.get('material'))}",
            f"- slicer_profile_hint: {self._runtime_value(settings.get('slicer_profile_hint') or experiment_spec.get('slicer_profile_hint'))}",
            f"- layer_height_mm: {self._runtime_value(settings.get('layer_height_mm') or experiment_spec.get('layer_height_mm'))}",
            f"- nozzle_diameter_mm: {self._runtime_value(settings.get('nozzle_diameter_mm') or experiment_spec.get('nozzle_diameter_mm'))}",
            f"- first_layer_height_mm: {self._runtime_value(settings.get('first_layer_height_mm') or experiment_spec.get('first_layer_height_mm'))}",
            f"- slow_first_layer_enabled: {self._runtime_value(settings.get('slow_first_layer_enabled') if 'slow_first_layer_enabled' in settings else experiment_spec.get('slow_first_layer_enabled'))}",
            f"- first_layer_speed_mm_s: {self._runtime_value(settings.get('first_layer_speed_mm_s') or experiment_spec.get('first_layer_speed_mm_s'))}",
            f"- bed_temperature_c: {self._runtime_value(settings.get('bed_temperature_c') or experiment_spec.get('bed_temperature_c'))}",
            f"- first_layer_bed_temperature_c: {self._runtime_value(settings.get('first_layer_bed_temperature_c') or experiment_spec.get('first_layer_bed_temperature_c'))}",
            f"- wall_thickness_mm: {self._runtime_value(settings.get('wall_thickness_mm') or experiment_spec.get('wall_thickness_mm'))}",
            f"- cell_size_mm: {self._runtime_value(settings.get('cell_size_mm') or experiment_spec.get('cell_size_mm'))}",
            f"- relative_density: {self._runtime_value(settings.get('relative_density') or experiment_spec.get('relative_density'))}",
            f"- skirt_enabled: {self._runtime_value(settings.get('skirt_enabled') if 'skirt_enabled' in settings else experiment_spec.get('skirt_enabled'))}",
            f"- bottom_cap_enabled: {self._runtime_value(settings.get('bottom_cap_enabled') if 'bottom_cap_enabled' in settings else experiment_spec.get('bottom_cap_enabled'))}",
            f"- top_cap_enabled: {self._runtime_value(settings.get('top_cap_enabled') if 'top_cap_enabled' in settings else experiment_spec.get('top_cap_enabled'))}",
            f"- top_bottom_cap: {self._runtime_value(settings.get('top_bottom_cap') if 'top_bottom_cap' in settings else experiment_spec.get('top_bottom_cap'))}",
            f"- skin_thickness_mm: {self._runtime_value(settings.get('skin_thickness_mm') if 'skin_thickness_mm' in settings else experiment_spec.get('skin_thickness_mm'))}",
            f"- expected_mass_g: {self._runtime_value(settings.get('expected_mass_g') or specimen_payload.get('expected_mass_g') or experiment_spec.get('expected_mass_g'))}",
            f"- input_model_path: {self._runtime_value(settings.get('input_model_path') or specimen_payload.get('stl_path'))}",
            f"- output_gcode_path: {self._runtime_value(settings.get('output_gcode_path') or specimen_payload.get('sliced_path'))}",
            f"- slicer_simulated: {self._runtime_value(settings.get('simulated'))}",
            f"- slicer_command: {self._runtime_command(settings.get('resolved_command'))}",
            "",
            "Printer Bridge 결과:",
            f"- printer_prepare_status: {self._runtime_value(specimen_payload.get('printer_prepare_status'))}",
            f"- printer_mode: {self._runtime_value(specimen_payload.get('printer_mode'))}",
            f"- printer_path: {self._runtime_value(specimen_payload.get('printer_path'))}",
            f"- printer_state: {self._runtime_value(printer.get('state'))}",
            f"- bridge_transport: {self._runtime_value(printer_transport.get('transport') or printer.get('transfer'))}",
            f"- storage: {storage_status}",
            f"- transfer_endpoint: {self._runtime_value(printer_transport.get('upload_endpoint') or printer.get('artifact_url'))}",
            f"- upload_status: {self._runtime_value(upload_result.get('status') or upload_result.get('failure_code'))}",
            f"- upload_http_status: {self._runtime_value(upload_result.get('status_code'))}",
            f"- upload_elapsed_sec: {self._runtime_value(upload_result.get('elapsed_sec'))}",
            f"- upload_timeout_sec: {self._runtime_value(upload_result.get('timeout_sec'))}",
            f"- upload_bytes: {self._runtime_value(upload_result.get('bytes'))}",
            f"- start_status: {self._runtime_value(start_result.get('status') or start_result.get('failure_code'), 'ok' if start_result.get('ok') else 'n/a')}",
            f"- start_http_status: {self._runtime_value(start_result.get('status_code'))}",
            f"- gcode_validation: {self._runtime_value(gcode_validation.get('failure_code'), 'ok' if gcode_validation.get('ok') else 'n/a')}",
            f"- slicer_result: {self._runtime_value(slicer_result.get('failure_code'), 'ok' if slicer_result.get('ok') else 'n/a')}",
            f"- print_result: {self._runtime_value(print_result.get('status'))}",
            f"- ejection_result: {self._runtime_value(ejection_result.get('status'))}",
            "",
            "적용 중인 단계:",
            *self._runtime_step_lines(specimen_payload.get("step_trace")),
            "",
            "다음 단계는 GuardianAgent의 제조성/안전성 검증으로 넘깁니다.",
        ]
        return "\n".join(lines)

    @staticmethod
    def _printer_storage_summary(storage_result: Any, selected_storage: Any) -> str:
        """Summarize selected printer storage readiness for operator-facing runtime text."""
        selected = str(selected_storage or "storage")
        if not isinstance(storage_result, dict):
            return selected
        if not storage_result.get("ok", False):
            return f"{selected} ({storage_result.get('failure_code', 'status_failed')})"
        payload = storage_result.get("payload") if isinstance(storage_result.get("payload"), dict) else storage_result
        entries = payload.get("storage_list") if isinstance(payload.get("storage_list"), list) else []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or entry.get("path") or "").strip("/")
            if name == selected:
                available = entry.get("available", "unknown")
                read_only = entry.get("read_only", "unknown")
                return f"{selected} available={available} read_only={read_only}"
        return selected

    async def _record_pending_specimen_input(self, specimen_payload: dict[str, Any]) -> None:
        input_request = specimen_payload.get("input_request") if isinstance(specimen_payload.get("input_request"), dict) else {}
        prompt = str(input_request.get("prompt") or "").strip()
        if not prompt:
            operator_messages = specimen_payload.get("operator_messages") if isinstance(specimen_payload.get("operator_messages"), list) else []
            prompt = "\n".join(str(item) for item in operator_messages if str(item).strip())
        prompt = prompt or "Specimen Making Agent가 작업자 입력을 기다립니다."
        self._state.run_metadata["pending_specimen_input"] = {
            "type": str(input_request.get("type") or "specimen_operator_input"),
            "specimen_id": specimen_payload.get("specimen_id"),
            "input_request": input_request,
        }
        await self._append_planning_message(
            {
                "role": "printer_ai",
                "content": prompt,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "model": "specimen_agent",
                "ok": True,
                "pending_operator_input": True,
                "specimen": specimen_payload,
            },
            event_type="planning_specimen_input_required",
            message="SpecimenMakingAgent waiting for operator input.",
        )

    async def _handle_pending_specimen_operator_input(self, *, message: str, session_id: str | None) -> dict[str, Any]:
        pending = self._state.run_metadata.get("pending_specimen_input")
        pending = pending if isinstance(pending, dict) else {}
        request_type = str(pending.get("type", "")).strip()
        input_request = pending.get("input_request") if isinstance(pending.get("input_request"), dict) else {}
        if request_type == "printer_test_path_choice":
            choice = self._parse_specimen_printer_choice(message)
            if not choice:
                await self._append_planning_message(
                    {
                        "role": "printer_ai",
                        "content": "Specimen Making Agent 선택지가 명확하지 않습니다. `가상 브릿지`, `설치 프린터`, `실제 출력` 중 하나로 답해주세요.",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "model": "specimen_agent",
                        "ok": True,
                        "pending_operator_input": True,
                    },
                    event_type="planning_specimen_input_required",
                    message="SpecimenMakingAgent printer path choice still pending.",
                )
                return {"ok": True, "message": "SpecimenMakingAgent waiting for valid printer path choice.", "session": self.planning_snapshot(session_id=session_id)}

            experiment_spec = self._apply_specimen_printer_choice_to_spec(dict(self._state.current_experiment_spec or {}), choice)
            if rejection := self._test_profile_rejection(experiment_spec["test_mode_profile"]):
                return rejection
            from agents.specimen.agent import SpecimenMakingAgent
            try:
                experiment_spec = SpecimenMakingAgent.reviewed_inputs(self._state, experiment_spec)
            except ValueError as exc:
                return {"ok": False, "status": "blocked", "failure_code": "SETTINGS_PLAN_CONFLICT", "message": str(exc)}
            experiment_spec.setdefault("test_mode_autofill", True)
            experiment_spec.setdefault("test_mode_llm_generated", True)
            self._state.current_experiment_spec = experiment_spec
            self._state.run_metadata["last_specimen_printer_choice"] = choice
            self._state.run_metadata.pop("pending_specimen_input", None)
            await self._append_planning_message(
                {
                    "role": "system",
                    "content": (
                        "SYSTEM_EVENT: OPERATOR_INPUT_APPLIED\n"
                        "agent=SpecimenMakingAgent\n"
                        f"printer_path={choice}\n"
                        "status=retry"
                    ),
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "ok": True,
                },
                event_type="planning_handoff",
                message="SpecimenMakingAgent operator input received.",
            )
            return await self._resume_specimen_after_operator_input(experiment_spec=experiment_spec, session_id=session_id)

        if request_type == "printer_assignment":
            if str(message).strip().lower() not in {"retry", "재시도"}:
                return {"ok": True, "message": input_request["prompt"], "session": self.planning_snapshot(session_id=session_id)}
            if not self._state.run_metadata.get("specimen_pipeline"):
                self._state.run_metadata.pop("pending_specimen_input", None)
            return await self._resume_specimen_after_operator_input(
                experiment_spec=dict(self._state.current_experiment_spec or {}), session_id=session_id)

        if request_type == "printer_connection_info":
            if not self._is_connection_retry_message(message):
                connection_path = str(
                    input_request.get("connection_memory_path")
                    or input_request.get("settings_path")
                    or "memory/printer_connection.json"
                )
                provider = str(input_request.get("provider") or "selected printer bridge")
                await self._append_planning_message(
                    {
                        "role": "printer_ai",
                        "content": f"`{connection_path}`에 {provider} 연결 정보를 채운 뒤 `연결정보 입력 완료`라고 보내면 재시도합니다.",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "model": "specimen_agent",
                        "ok": True,
                        "pending_operator_input": True,
                    },
                    event_type="planning_specimen_input_required",
                    message="SpecimenMakingAgent connection info still pending.",
                )
                return {"ok": True, "message": "SpecimenMakingAgent waiting for selected printer bridge connection info.", "session": self.planning_snapshot(session_id=session_id)}
            if not self._state.run_metadata.get("specimen_pipeline"):
                self._state.run_metadata.pop("pending_specimen_input", None)
            return await self._resume_specimen_after_operator_input(
                experiment_spec=dict(self._state.current_experiment_spec or {}),
                session_id=session_id,
            )

        self._state.run_metadata.pop("pending_specimen_input", None)
        return {"ok": False, "message": f"Unknown pending specimen input type: {request_type}", "session": self.planning_snapshot(session_id=session_id)}

    def _should_route_specimen_printer_choice(self, message: str) -> bool:
        """Give explicit printer-path answers priority over the orchestrator chat."""
        if not self._parse_specimen_printer_choice(message):
            return False
        pending = self._state.run_metadata.get("pending_specimen_input")
        if isinstance(pending, dict) and pending:
            return True
        spec = self._state.current_experiment_spec if isinstance(self._state.current_experiment_spec, dict) else {}
        if self._is_live_gui_test_handoff_spec(spec) and not self._specimen_printer_path(spec):
            return True
        for entry in reversed(session_context_window.reusable_rows(self, self._planning_messages[-8:])):
            if not isinstance(entry, dict) or entry.get("attachment_scope"):
                continue
            if entry.get("pending_operator_input"):
                request = entry.get("input_request")
                if not isinstance(request, dict):
                    specimen = entry.get("specimen") if isinstance(entry.get("specimen"), dict) else {}
                    request = specimen.get("input_request") if isinstance(specimen.get("input_request"), dict) else {}
                if str(request.get("type", "")).strip() == "printer_test_path_choice":
                    return True
            content = str(entry.get("content", ""))
            if "가상 브릿지" in content and "설치 프린터" in content and "실제 출력" in content:
                return True
        return False

    def _ensure_pending_specimen_printer_choice(self) -> None:
        """Recover printer-path pending state if the browser/server session lost it."""
        spec = self._state.current_experiment_spec if isinstance(self._state.current_experiment_spec, dict) else {}
        self._state.run_metadata["pending_specimen_input"] = {
            "type": "printer_test_path_choice",
            "specimen_id": spec.get("specimen_id"),
            "input_request": {
                "type": "printer_test_path_choice",
                "choices": ["virtual_bridge", "installed_printer", "physical_print"],
            },
        }

    @staticmethod
    def _is_live_gui_test_handoff_spec(spec: dict[str, Any]) -> bool:
        return bool(spec.get("test_mode_autofill") or spec.get("test_mode_llm_generated"))

    @staticmethod
    def _specimen_printer_path(spec: dict[str, Any]) -> str:
        for key in ("printer_test_path", "test_printer_path", "printer_bridge_mode", "printer_test_mode"):
            value = str(spec.get(key, "")).strip()
            if value:
                return value
        return ""

    @staticmethod
    def _parse_inline_test_mode_printer_choice(message: str) -> str:
        """Parse one-shot Live GUI test commands like `테스트 모드, 실제 출력`."""
        if not DesignInputs._should_trigger_test_design(message):
            return ""
        return DesignInputs._parse_specimen_printer_choice(message)

    def _apply_specimen_printer_choice_to_spec(self, spec: dict[str, Any], choice: str) -> dict[str, Any]:
        """Apply the SpecimenMakingAgent printer path choice to a spec/constraint payload."""
        normalized = str(choice or "").strip()
        if normalized not in {"virtual_bridge", "installed_printer", "physical_print"}:
            return dict(spec)

        updated = dict(spec)
        explicit_policy = (
            self._normalize_execution_policy(updated.get("execution_policy"))
            if isinstance(updated.get("execution_policy"), dict)
            else {}
        )
        existing_profile = updated.get("test_mode_profile")
        if (
            isinstance(existing_profile, dict)
            and existing_profile.get("schema") == "resolved_test_mode_execution_profile.v1"
            and existing_profile.get("profile_id") == normalized
        ):
            resolved_profile = dict(existing_profile)
        else:
            resolved_profile = TestModeExecutionProfileStore(
                self._test_mode_execution_profiles_path
            ).resolve(normalized)
        saved_policy = dict(resolved_profile.get("execution_policy", {}))
        final_policy = self._normalize_execution_policy({**saved_policy, **explicit_policy})
        resolved_profile["execution_policy"] = dict(final_policy)
        printer_flow = (
            dict(resolved_profile.get("printer_flow", {}))
            if isinstance(resolved_profile.get("printer_flow"), dict)
            else {}
        )
        print_body_skipped = printer_flow.get("print_body") == "skip"
        physical_specimen_created = final_policy.get("printer") == "execute" and not print_body_skipped
        resolved_profile["derived"] = {
            "operator_teleop_required": (
                final_policy.get("manipulation") == "preflight_only"
                and final_policy.get("lab_equipment") == "execute"
            ),
            "external_specimen_materialization_required": (
                not physical_specimen_created and final_policy.get("lab_equipment") == "execute"
            ),
            "physical_specimen_created_by_printer": physical_specimen_created,
        }
        updated["printer_test_path"] = normalized
        updated["test_mode_profile"] = resolved_profile
        updated["execution_policy"] = final_policy
        printer_live = final_policy.get("printer") == "execute"
        equipment_live = final_policy.get("lab_equipment") == "execute"
        updated["test_printer_transport"] = "real" if printer_live else "virtual"
        updated["allow_test_printer_live"] = printer_live
        updated["allow_test_equipment_live"] = equipment_live
        updated["equipment_agentic_confirm_execute"] = equipment_live
        updated["prefer_http_artifact"] = printer_live

        print_request = dict(updated.get("print", {})) if isinstance(updated.get("print"), dict) else {}
        if printer_live:
            calibration = (
                {"bed_leveling": False, "flow_cali": False}
                if print_body_skipped
                else self._print_start_calibration_flags(paths=self._paths)
            )
            print_request.update(
                {
                    "start_immediately": True,
                    "physical_intent": True,
                    "confirm_physical_print": True,
                    "stop_after_start": False,
                    "use_ejection_only_project_file": print_body_skipped,
                    "prefer_http_artifact": True,
                    "post_publish_observation_timeout_sec": 180 if not print_body_skipped else 120,
                    **calibration,
                }
            )
        else:
            print_request.update(
                {
                    "start_immediately": False,
                    "physical_intent": False,
                    "confirm_physical_print": False,
                    "stop_after_start": False,
                    "use_ejection_only_project_file": False,
                    "prefer_http_artifact": False,
                }
            )
        updated["print"] = print_request
        ejection_request = dict(updated.get("ejection", {})) if isinstance(updated.get("ejection"), dict) else {}
        auto_ejection = bool(printer_flow.get("auto_ejection", True))
        if printer_live and print_body_skipped:
            ejection_request.update(
                {
                    "enabled": auto_ejection,
                    "allow_ejection": auto_ejection,
                    "use_ejection_only_project_file": True,
                    "skip_cooldown_wait": printer_flow.get("cooling_wait") == "skip",
                    "source": f"{normalized}_ejection_only_project_file",
                }
            )
        elif printer_live:
            ejection_request.update(
                {
                    "enabled": auto_ejection,
                    "allow_ejection": auto_ejection,
                    "use_ejection_only_project_file": False,
                    "skip_cooldown_wait": False,
                    "source": "physical_print_tail" if normalized == "physical_print" else f"{normalized}_print_tail",
                }
            )
        elif ejection_request:
            ejection_request.update(
                {
                    "use_ejection_only_project_file": False,
                }
            )
        if ejection_request:
            updated["ejection"] = ejection_request
        return updated

    @staticmethod
    def _strip_specimen_printer_choice_from_spec(spec: dict[str, Any]) -> dict[str, Any]:
        """Force bare Live GUI `테스트 모드` to ask SpecimenMakingAgent for the printer path."""
        updated = dict(spec)
        for key in (
            "printer_test_path",
            "test_printer_path",
            "printer_bridge_mode",
            "printer_test_mode",
            "test_printer_transport",
            "allow_test_printer_live",
            "allow_test_equipment_live",
            "equipment_agentic_confirm_execute",
        ):
            updated.pop(key, None)
        print_request = dict(updated.get("print", {})) if isinstance(updated.get("print"), dict) else {}
        if print_request:
            print_request.update(
                {
                    "start_immediately": False,
                    "physical_intent": False,
                    "confirm_physical_print": False,
                    "stop_after_start": False,
                }
            )
            updated["print"] = print_request
        return updated

    async def _resume_specimen_after_operator_input(self, *, experiment_spec: dict[str, Any], session_id: str | None) -> dict[str, Any]:
        try:
            if self._state.run_metadata.get("specimen_pipeline"):
                from app.specimen_pipeline import resume_queue
                from app.resume_routing import _guardian_resume_hold
                tail = await resume_queue(self, _guardian_resume_hold, operator_retry=True)
                return {**tail, "session": self.planning_snapshot(session_id=session_id)}
            else:
                tail = await self._run_specimen_guardian_tail(experiment_spec)
            ok = bool(tail.get("ok", False))
            message = str(tail.get("message", "SpecimenMakingAgent resumed."))
        except Exception as exc:
            await self._append_planning_message(
                {
                    "role": "printer_ai",
                    "content": (
                        "Specimen Making Agent 재시도에 실패했습니다.\n"
                        f"error={exc.__class__.__name__}: {exc}"
                    ),
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "ok": False,
                },
                event_type="planning_specimen_result",
                level="ERROR",
                message="SpecimenMakingAgent resume failed.",
            )
            ok = False
            message = "SpecimenMakingAgent resume failed."
        self._schedule_post_run_vllm_transition()
        return {"ok": ok, "message": message, "session": self.planning_snapshot(session_id=session_id)}

    @staticmethod
    def _is_planning_test_spec(experiment_spec: dict[str, Any]) -> bool:
        """Return whether Live GUI handoff represents test-mode execution."""
        return bool(
            experiment_spec.get("test_mode_autofill")
            or experiment_spec.get("test_mode_llm_generated")
            or experiment_spec.get("printer_test_path")
            or experiment_spec.get("test_printer_path")
            or experiment_spec.get("printer_bridge_mode")
            or experiment_spec.get("printer_test_mode")
        )

    def _apply_test_cycle_surface_cap_policy(
        self,
        experiment_spec: dict[str, Any],
        *,
        cycle_index: int,
    ) -> dict[str, Any]:
        """Keep generated test-loop STL artifacts free of CAE-only surface platens."""
        if "geometry_request" in experiment_spec:
            return experiment_spec
        if not self._is_planning_test_spec(experiment_spec):
            return experiment_spec
        updated = dict(experiment_spec)
        updated["top_cap_enabled"] = False
        updated["bottom_cap_enabled"] = False
        updated["top_bottom_cap"] = False
        updated["skin_thickness_mm"] = 0.0
        updated["require_flat_compression_faces"] = False
        updated["test_loop_surface_caps_disabled"] = True
        updated["analysis_platen_policy"] = {
            "top": True,
            "bottom": True,
            "applies_to": "cae_only_not_generated_stl",
        }
        constraints = updated.get("constraints") if isinstance(updated.get("constraints"), dict) else {}
        updated["constraints"] = {
            **constraints,
            "top_cap_enabled": False,
            "bottom_cap_enabled": False,
            "top_bottom_cap": False,
            "skin_thickness_mm": 0.0,
            "require_flat_compression_faces": False,
            "test_loop_surface_caps_disabled": True,
        }
        return updated

    def _merge_planning_agent_data(self, stage: Stage, data: dict[str, Any]) -> None:
        """Mirror RunLoop state merging for Live GUI's manual handoff chain."""
        if isinstance(data, dict):
            self._state.run_metadata[f"{stage.value}_agent_payload"] = data
            if isinstance(data.get("design_report"), dict):
                self._state.run_metadata["design_report"] = data["design_report"]
            if isinstance(data.get("design_agent_report"), dict):
                self._state.run_metadata["latest_design_agent_report"] = data["design_agent_report"]
            if isinstance(data.get("design_candidate"), dict):
                self._state.run_metadata["design_candidate"] = data["design_candidate"]
            if isinstance(data.get("handoff_packet"), dict):
                self._state.run_metadata[f"{stage.value}_handoff_packet"] = data["handoff_packet"]
                packets = self._state.run_metadata.get("handoff_packets")
                if not isinstance(packets, list):
                    packets = []
                packets.append({"stage": stage.value, "packet": data["handoff_packet"]})
                self._state.run_metadata["handoff_packets"] = packets[-20:]
            if isinstance(data.get("decisions"), list):
                self._state.run_metadata[f"{stage.value}_decision_register"] = data["decisions"]
            if isinstance(data.get("metrics"), dict):
                self._state.run_metadata[f"{stage.value}_metrics"] = data["metrics"]
            if isinstance(data.get("mission_contract"), dict):
                self._state.run_metadata["mission_contract"] = data["mission_contract"]
                self._state.run_metadata["latest_mission_contract"] = data["mission_contract"]
            if isinstance(data.get("orchestration_plan"), dict):
                plans = self._state.run_metadata.get("orchestration_plans")
                if not isinstance(plans, list):
                    plans = []
                plans.append(data["orchestration_plan"])
                self._state.run_metadata["orchestration_plans"] = plans[-20:]
                self._state.run_metadata["latest_orchestration_plan"] = data["orchestration_plan"]
            if isinstance(data.get("fabrication_report"), dict):
                self._state.run_metadata["fabrication_report"] = data["fabrication_report"]
                self._state.run_metadata[f"{stage.value}_fabrication_report"] = data["fabrication_report"]
            if isinstance(data.get("specimen_agent_report"), dict):
                self._state.run_metadata["latest_specimen_agent_report"] = data["specimen_agent_report"]
            if isinstance(data.get("specimen_fabricated"), dict):
                self._state.run_metadata["specimen_fabricated"] = data["specimen_fabricated"]
            if isinstance(data.get("printer_preflight"), dict):
                self._state.run_metadata["printer_preflight"] = data["printer_preflight"]
            if isinstance(data.get("vision_report"), dict):
                self._state.run_metadata["vision_report"] = data["vision_report"]
                self._state.run_metadata[f"{stage.value}_vision_report"] = data["vision_report"]
            if isinstance(data.get("vision_preflight"), dict):
                self._state.run_metadata["vision_preflight"] = data["vision_preflight"]
            if isinstance(data.get("vision_agent_report"), dict):
                self._state.run_metadata["latest_vision_agent_report"] = data["vision_agent_report"]
            if isinstance(data.get("vision_signal"), dict):
                self._state.run_metadata["vision_signal"] = data["vision_signal"]
            if isinstance(data.get("vision_operator_intervention"), dict):
                self._state.run_metadata["vision_operator_intervention"] = data["vision_operator_intervention"]
            if isinstance(data.get("active_cam_artifact_update"), dict):
                apply_active_cam_artifact_update(
                    self._state.run_metadata,
                    data["active_cam_artifact_update"],
                )
            if isinstance(data.get("utm_completion_artifact_update"), dict):
                apply_utm_completion_artifact_update(
                    self._state.run_metadata,
                    data["utm_completion_artifact_update"],
                )
            if isinstance(data.get("manipulation_report"), dict):
                self._state.run_metadata["manipulation_report"] = data["manipulation_report"]
                self._state.run_metadata[f"{stage.value}_manipulation_report"] = data["manipulation_report"]
            if isinstance(data.get("manipulation_agent_report"), dict):
                self._state.run_metadata["latest_manipulation_agent_report"] = data["manipulation_agent_report"]
            if isinstance(data.get("manipulation_preflight"), dict):
                self._state.run_metadata["manipulation_preflight"] = data["manipulation_preflight"]
            if isinstance(data.get("robot_task_result"), dict):
                self._state.run_metadata["robot_task_result"] = data["robot_task_result"]
                self._state.run_metadata[f"{stage.value}_robot_task_result"] = data["robot_task_result"]
        if "experiment_spec" in data:
            self._state.current_experiment_spec = data["experiment_spec"]
        if "experiment_objective" in data:
            self._state.current_experiment_objective = data["experiment_objective"]
        if "experiment_evaluation" in data and isinstance(data["experiment_evaluation"], dict):
            self._state.experiment_evaluations.append(data["experiment_evaluation"])
        specimen_result = data.get("specimen_result") if isinstance(data.get("specimen_result"), dict) else {}
        if specimen_result:
            self._state.run_metadata["specimen_result"] = self._merge_specimen_runtime_evidence(
                existing=self._state.run_metadata.get("specimen_result"),
                incoming=specimen_result,
            )
        if isinstance(specimen_result.get("experiment_evaluation"), dict):
            self._state.experiment_evaluations.append(specimen_result["experiment_evaluation"])
        if "observation" in data:
            if "utm_clear_execution" in data:
                self._state.latest_observations.update(data["observation"])
            else:
                self._state.latest_observations = data["observation"]
            if isinstance(data["observation"], dict):
                self._state.run_metadata["latest_vision_observation"] = data["observation"]
                self._merge_vision_completion_into_specimen_result(data["observation"], data)
        if "analysis" in data:
            self._state.latest_analysis.update(data["analysis"])
        if "manipulation" in data:
            manipulation = data["manipulation"] if isinstance(data["manipulation"], dict) else {}
            self._state.run_metadata["manipulation_result"] = manipulation
            self._state.latest_analysis["last_grasp_score"] = float(manipulation.get("grasp_score", 0.0))
        if "equipment_result" in data:
            equipment_result = data["equipment_result"] if isinstance(data["equipment_result"], dict) else {}
            self._state.run_metadata["equipment_result"] = equipment_result
            if isinstance(data.get("equipment_runtime_execution"), dict):
                self._state.run_metadata["equipment_runtime_execution"] = data["equipment_runtime_execution"]
            if isinstance(data.get("equipment_runtime_projection"), dict):
                self._state.run_metadata["equipment_runtime_projection"] = data["equipment_runtime_projection"]
            if isinstance(data.get("equipment_report"), dict):
                self._state.run_metadata["equipment_report"] = data["equipment_report"]
            if isinstance(data.get("utm_data_ready"), dict):
                self._state.run_metadata["utm_data_ready"] = data["utm_data_ready"]
            if isinstance(data.get("equipment_preflight"), dict):
                self._state.run_metadata["equipment_preflight"] = data["equipment_preflight"]
                equipment_result["equipment_preflight"] = data["equipment_preflight"]
            if "equipment_handoff" in data:
                self._state.run_metadata["equipment_handoff"] = data["equipment_handoff"]
            self._state.latest_analysis["equipment_ok"] = bool(equipment_result.get("ok", False))
            self._state.latest_analysis["equipment_status"] = str(equipment_result.get("status") or "")

            self._state.latest_analysis["equipment_program_id"] = str(equipment_result.get("program_id") or "")
            result_file = equipment_result.get("result_file") or equipment_result.get("utm_csv_path")
            if result_file:
                self._state.latest_analysis["equipment_result_file"] = str(result_file)
            failure_code = equipment_result.get("failure_code")
            if failure_code:
                self._state.latest_analysis["equipment_failure_code"] = str(failure_code)
        hardware_alerts_raw = data.get("hardware_alerts") if isinstance(data.get("hardware_alerts"), list) else []
        hardware_alert_single = data.get("hardware_alert") if isinstance(data.get("hardware_alert"), dict) else None
        hardware_alerts = [dict(item) for item in hardware_alerts_raw if isinstance(item, dict)]
        if hardware_alert_single:
            hardware_alerts.append(dict(hardware_alert_single))
        incident_records_raw = data.get("incident_records") if isinstance(data.get("incident_records"), list) else []
        incident_records = [dict(item) for item in incident_records_raw if isinstance(item, dict)]
        if hardware_alerts:
            stored_alerts = self._state.run_metadata.setdefault("hardware_alerts", [])
            if not isinstance(stored_alerts, list):
                stored_alerts = []
                self._state.run_metadata["hardware_alerts"] = stored_alerts
            seen_alert_ids = {str(item.get("alert_id")) for item in stored_alerts if isinstance(item, dict)}
            for alert in hardware_alerts:
                alert_id = str(alert.get("alert_id") or "")
                if alert_id and alert_id in seen_alert_ids:
                    incident = alert.get("incident_record")
                    if isinstance(incident, dict):
                        incident_records.append(dict(incident))
                    continue
                from utils.hardware_alert_lifecycle import record_alert, is_active
                alert = record_alert(self._state, alert)
                guardian_decision = alert.get("guardian_decision")
                if isinstance(guardian_decision, dict):
                    self._state.run_metadata["latest_guardian_decision"] = guardian_decision
                incident = alert.get("incident_record")
                if isinstance(incident, dict):
                    incident_records.append(dict(incident))
                device_class = str(alert.get("device_class") or "hardware")
                failure = str(alert.get("failure_code") or alert.get("status") or "alert")
                severity = str(alert.get("severity") or "warning")
                if is_active(alert):
                    self._state.device_health[device_class] = f"{severity}:{failure}"
        if incident_records:
            self._record_incident_records(incident_records)
        if "knowledge" in data:
            self._state.run_metadata["knowledge"] = data["knowledge"]
        if "bo_result" in data:
            self._state.run_metadata["bo_agent"] = data["bo_result"]
        if "experiment_spec_update" in data and isinstance(data["experiment_spec_update"], dict):
            self._state.run_metadata["bo_recommended_constraints"] = dict(data["experiment_spec_update"])
        if "guardian" in data:
            self._state.run_metadata["guardian"] = data["guardian"]
        self._state.run_metadata["last_stage_payload"] = {"stage": stage.value, "data": data}
        sync_manipulation_execution_status(self._state, stage)
        from utils.utm_clear_cycle import merge_utm_clear_cycle
        merge_utm_clear_cycle(self._state, stage, data)
        sync_specimen_execution_status(self._state, stage, data)
        self._compact_planning_runtime_state()

    def _merge_vision_completion_into_specimen_result(
        self,
        observation: dict[str, Any],
        data: dict[str, Any] | None = None,
    ) -> None:
        """Attach active-cam Vision verification back to the specimen completion record."""
        if not isinstance(observation, dict):
            return
        # Post-manipulation Vision controls UTM placement only. Preserve the
        # earlier active-camera confirmation that completed SPC ejection.
        decision = str((data or {}).get("transition_decision") or "")
        if decision in {"vision_utm_monitoring", "vision_equipment_handoff"}:
            return
        confirmation = observation.get("spc_autoejection_confirmation")
        active_check = observation.get("active_cam_ejection_check")
        if not isinstance(confirmation, dict) and not isinstance(active_check, dict):
            return
        specimen = self._state.run_metadata.get("specimen_result")
        if not isinstance(specimen, dict) or retains_part_on_bed(specimen):
            return
        updated = dict(specimen)
        confirmed = confirm_printer_pickup(self._state, specimen, observation, getattr(self, "_paths", None))
        # A newer active-camera observation is authoritative.  Do not retain a
        # prior confirmation after the next capture reports a failure.
        if isinstance(confirmation, dict):
            updated["vision_completion_signal"] = dict(confirmation)
        if isinstance(active_check, dict):
            updated["active_cam_ejection_check"] = dict(active_check)
        signal = data.get("vision_signal") if isinstance(data, dict) and isinstance(data.get("vision_signal"), dict) else {}
        updated["vision_verification"] = {
            "schema": "specimen_completion_vision_verification.v1",
            "status": "confirmed" if confirmed else "observed",
            "confirmed": confirmed,
            "source_agent": "vision_agent",
            "consumer_agent": "specimen_agent",
            "vision_signal": dict(signal) if isinstance(signal, dict) else {},
        }
        updated["autoejection_completion_verified"] = confirmed
        fabrication = dict(updated.get("fabrication_report")) if isinstance(updated.get("fabrication_report"), dict) else {}
        if fabrication:
            outcome = dict(fabrication.get("fabrication_outcome")) if isinstance(fabrication.get("fabrication_outcome"), dict) else {}
            outcome.update({
                "autoejection_status": "complete" if confirmed else "awaiting_vision_confirmation",
                "vision_confirmation_status": "confirmed" if confirmed else "not_confirmed",
            })
            fabrication["fabrication_outcome"] = outcome
            updated["fabrication_report"] = fabrication
            self._state.run_metadata["fabrication_report"] = fabrication
            self._state.run_metadata["specimen_fabrication_report"] = fabrication
        fabricated = dict(updated.get("specimen_fabricated")) if isinstance(updated.get("specimen_fabricated"), dict) else {}
        if fabricated:
            summary = dict(fabricated.get("fabrication_summary")) if isinstance(fabricated.get("fabrication_summary"), dict) else {}
            summary.update({
                "autoejection_status": "complete" if confirmed else "awaiting_vision_confirmation",
                "vision_confirmation_status": "confirmed" if confirmed else "not_confirmed",
            })
            fabricated["fabrication_summary"] = summary
            updated["specimen_fabricated"] = fabricated
            self._state.run_metadata["specimen_fabricated"] = fabricated
        agent_report = dict(updated.get("specimen_agent_report")) if isinstance(updated.get("specimen_agent_report"), dict) else {}
        if agent_report:
            gate = dict(agent_report.get("autoejection_gate")) if isinstance(agent_report.get("autoejection_gate"), dict) else {}
            gate.update({"status": "complete" if confirmed else "waiting", "vision_confirmed": confirmed})
            agent_report["autoejection_gate"] = gate
            updated["specimen_agent_report"] = agent_report
            self._state.run_metadata["specimen_agent_report"] = agent_report
            self._state.run_metadata["latest_specimen_agent_report"] = agent_report
        self._state.run_metadata["specimen_result"] = updated

    def _compact_planning_runtime_state(self) -> None:
        """Keep Live GUI handoff state bounded after agent payload merges."""
        from app.sea_design_review import LATEST as sea_proposal
        metadata = self._state.run_metadata
        # UI summaries are not execution state. Preserve exact owner inputs and
        # durable authorization/once-only records; never rederive them from the
        # shortened presentation. Keep the root and authority objects stable for
        # a suspended handoff's captured scope/readback closures.
        authority_keys = (
            "vision_cycle_preparation", "vision_cycle_ros_reload", "runtime_approvals", "approval_blocked_stage",
            "rs_preparation", "guardian_rollout_starts",
            "experimental_setup_snapshot", "experimental_setup_source", "bo_settings", "catalog_search_id", sea_proposal,
            "test_mode_profile", "execution_policy", "availability_reports",
            "orchestrator_checkpoints", "orchestrator_planning_boundary",
            "orchestrator_observation_refresh", "orchestrator_observation_task",
            "orchestrator_stage_entry_key", "orchestrator_review_revision",
            "orchestrator_incoming_handoff", "orchestrator_pending_handoff", "orchestrator_waiting_entry",
            "operator_followup_queue", "operator_followup_context", "bo_initial_design",
            "next_design_request", "bo_recommended_constraints", "orchestrator_design_contract",
            "specimen_result", "robot_task_result", "clearance_review_recovery",
            "specimen_pipeline", "catalog_observations", "workcell", "fixture_release", "transfer_tare", "transfer_mass",
            "mtc_execution", "mtc_clear_execution", "completed_cycle_retries", "pending_specimen_input",
            "utm_verifications", "utm_clear_execution", "utm_clear_requirement",
            "manipulation_skill_attempts", "manipulation_vision_admission", "manipulation_startup_retry",
            "recovery_design_limit", "recovery_resume_stage", "archived_postprocessing_request",
            "completed_recovery_design_limit", "completed_archived_postprocessing",
            PLANNING_RESUME_CONTEXT_KEY, "_planning_workflow_controls_reset",
        )
        authority = {key: metadata[key] for key in authority_keys if key in metadata}
        # Retain the admission snapshot across compaction without polling it.
        presentation = metadata.get("live_presentation")
        # This per-instance result is journalled only after Guardian and fixture release.
        current = (metadata.get("bo_agent") or {}).get("catalog_observation")
        compact = self._compact_planning_run_metadata(metadata)
        if current:
            compact.setdefault("bo_agent", {})["catalog_observation"] = current
        metadata.clear()
        metadata.update(compact)
        metadata.update(authority)
        if presentation is not None:
            metadata["live_presentation"] = presentation
        # The reviewed Design output is also the input to the first printer
        # task. A second UI depth cap changes nested geometry receipts and
        # breaks exact matching when the same run retries MAN preparation.
        boundary = metadata.get("orchestrator_planning_boundary") or {}
        if self._state.stage == Stage.SPECIMEN and boundary.get("workcell_review_required"):
            self._state.current_experiment_spec = deepcopy(self._state.current_experiment_spec)
        else:
            self._state.current_experiment_spec = compact_runtime_payload(self._state.current_experiment_spec)
        self._state.current_experiment_objective = compact_runtime_payload(self._state.current_experiment_objective)
        self._state.latest_observations = compact_runtime_payload(self._state.latest_observations)
        self._state.latest_analysis = compact_runtime_payload(self._state.latest_analysis)
        # Each record is already bounded on ingestion. Applying a UI list limit
        # to this scientific ledger would discard the latest observations after
        # 80 records (a cycle may produce both a print and a test evaluation).
        self._state.experiment_evaluations = [
            compact_runtime_payload(row) for row in self._state.experiment_evaluations
        ]
        trim_runtime_memory()

    _merge_specimen_runtime_evidence = staticmethod(merge_printer_evidence)

    def _planning_stage_role(self, stage: Stage, module_runtime: dict[str, Any] | None = None) -> str:
        fixed_role = {
            Stage.VISION: "vision_ai",
            Stage.MANIPULATION: "manipulation_ai",
            Stage.EQUIPMENT: "equipment_ai",
            Stage.ANALYSIS: "analysis_ai",
            Stage.KNOWLEDGE: "knowledge_ai",
            Stage.GUARDIAN: "guardian",
        }.get(stage)
        if fixed_role:
            return fixed_role
        runtime = module_runtime if isinstance(module_runtime, dict) else {}
        for key in ("effective_handler", "handler"):
            handler = str(runtime.get(key) or "").strip()
            if handler.startswith("agent."):
                return handler.removeprefix("agent.")
            if handler:
                return handler.replace(".", "_")
        return f"{stage.value}_agent" if stage.value not in {Stage.IDLE.value, Stage.COMPLETE.value, Stage.ERROR.value} else "system"
