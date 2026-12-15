"""Track the selected job, communication attempts and completion."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any
from orchestrator.langgraph_runtime import compact_runtime_payload
from orchestrator.state import Stage
from device_bridges.bambu_bridge import PrinterDeviceBridgeManager
from utils.config_loader import load_all_configs
from app.control.incidents import IncidentHandling


class PrinterCompletion:
    @staticmethod
    def _float_or_none(value: Any) -> float | None:
        try:
            if value in ("", None):
                return None
            return float(value)
        except (TypeError, ValueError):
            return None

    @classmethod
    def _specimen_printer_completion_wait_required(
        cls,
        experiment_spec: dict[str, Any],
        specimen_payload: dict[str, Any],
    ) -> bool:
        if specimen_payload.get("requires_operator_input") or specimen_payload.get("ok") is False:
            return False
        printer_path = str(
            specimen_payload.get("printer_path")
            or cls._specimen_printer_path(experiment_spec)
            or ""
        ).strip()
        if printer_path not in {"installed_printer", "physical_print", "actual_print", "bambulab_x2d", "live"}:
            return False
        status = str(specimen_payload.get("printer_prepare_status") or "").upper()
        start_statuses = {
            "TEST_PRINTER_EJECTION_PROJECT_STARTED",
            "PRINT_STARTED",
            "PRINT_STARTED_WITH_AUTOEJECTION_TAIL",
        }
        print_result = specimen_payload.get("print_result") if isinstance(specimen_payload.get("print_result"), dict) else {}
        post_publish = print_result.get("post_publish_status") if isinstance(print_result.get("post_publish_status"), dict) else {}
        return bool(
            status in start_statuses
            or print_result.get("published")
            or str(print_result.get("status") or "").strip().lower() == "started"
            or str(post_publish.get("status") or "").strip().lower() == "running"
        )

    @classmethod
    def _printer_completion_wait_timing(
        cls,
        experiment_spec: dict[str, Any],
        specimen_payload: dict[str, Any],
    ) -> tuple[float, float]:
        from utils.printer_wait_timing import completion_wait_timing
        return completion_wait_timing(experiment_spec, specimen_payload)

    @staticmethod
    def _printer_completion_progress_fields(status_payload: dict[str, Any]) -> dict[str, Any]:
        device_screen = status_payload.get("device_screen") if isinstance(status_payload.get("device_screen"), dict) else {}
        progress_panel = device_screen.get("progress_panel") if isinstance(device_screen.get("progress_panel"), dict) else {}
        job = device_screen.get("job") if isinstance(device_screen.get("job"), dict) else {}
        progress = PrinterCompletion._float_or_none(progress_panel.get("progress_percent"))
        if progress is None:
            progress = PrinterCompletion._float_or_none(job.get("progress_percent"))
        return {
            "state": str(progress_panel.get("state") or job.get("state") or status_payload.get("state") or status_payload.get("status") or ""),
            "progress_percent": progress,
            "job_name": str(progress_panel.get("job_name") or job.get("name") or ""),
            "task_id": str(progress_panel.get("task_id") or job.get("task_id") or ""),
            "current_layer": progress_panel.get("current_layer") if progress_panel.get("current_layer") is not None else job.get("current_layer"),
            "total_layers": progress_panel.get("total_layers") if progress_panel.get("total_layers") is not None else job.get("total_layers"),
            "remaining_min": progress_panel.get("remaining_min"),
            "failure_code": str(status_payload.get("failure_code") or IncidentHandling._first_failure_code(status_payload) or ""),
        }

    @staticmethod
    def _normalize_printer_job_name(value: Any) -> str:
        name = str(value or "").strip().replace("\\", "/").rsplit("/", 1)[-1]
        name = name.split("?", 1)[0].split("#", 1)[0].strip().lower()
        suffixes = (
            ".gcode.3mf",
            ".gcode",
            ".3mf",
        )
        changed = True
        while changed and name:
            changed = False
            for suffix in suffixes:
                if name.endswith(suffix):
                    name = name[: -len(suffix)].rstrip("._- ")
                    changed = True
                    break
        return name

    @classmethod
    def _expected_specimen_printer_job_names(
        cls,
        experiment_spec: dict[str, Any],
        specimen_payload: dict[str, Any],
    ) -> tuple[str, ...]:
        report = specimen_payload.get("fabrication_report") if isinstance(specimen_payload.get("fabrication_report"), dict) else {}
        thread = report.get("digital_thread") if isinstance(report.get("digital_thread"), dict) else {}
        print_result = specimen_payload.get("print_result") if isinstance(specimen_payload.get("print_result"), dict) else {}
        upload = print_result.get("upload") if isinstance(print_result.get("upload"), dict) else {}
        post_publish = print_result.get("post_publish_status") if isinstance(print_result.get("post_publish_status"), dict) else {}
        values = (
            specimen_payload.get("specimen_id"),
            experiment_spec.get("specimen_id"),
            thread.get("specimen_id"),
            upload.get("filename"),
            upload.get("file_name"),
            upload.get("remote_path"),
            upload.get("url"),
            print_result.get("sliced_path"),
            print_result.get("gcode_path"),
        )
        names = {
            normalized
            for value in values
            if (normalized := cls._normalize_printer_job_name(value))
        }
        return tuple(sorted(names))

    @classmethod
    def _printer_job_matches_expected(cls, observed: Any, expected_names: tuple[str, ...]) -> bool | None:
        observed_name = cls._normalize_printer_job_name(observed)
        if not expected_names:
            return None
        if not observed_name:
            return None
        return observed_name in expected_names

    @classmethod
    def _classify_specimen_printer_completion_status(
        cls,
        status_payload: dict[str, Any],
        *,
        started_seen: bool,
        expected_job_names: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        fields = cls._printer_completion_progress_fields(status_payload)
        state = str(fields.get("state") or "").strip()
        upper = state.upper()
        progress = cls._float_or_none(fields.get("progress_percent"))
        failure_code = str(fields.get("failure_code") or "")
        job_matches_current = cls._printer_job_matches_expected(fields.get("job_name"), expected_job_names)
        failed_states = {"FAILED", "FAIL", "ERROR", "CANCELLED", "CANCELED", "ABORTED"}
        running_states = {"RUNNING", "PRINTING", "PREPARE", "PREPARING", "HEATING", "SLICING"}
        complete_states = {"FINISH", "FINISHED"}
        if cls._is_transient_printer_communication_issue(status_payload):
            return {
                "status": "transient",
                **fields,
                "job_matches_current": job_matches_current,
                "message": failure_code or "Transient printer communication issue.",
            }
        if job_matches_current is False:
            return {
                "status": "stale_job",
                **fields,
                "job_matches_current": False,
                "message": "Ignoring printer state from a different job.",
            }
        if upper in failed_states:
            return {
                "status": "failed",
                **fields,
                "job_matches_current": job_matches_current,
                "message": f"Printer reported failed state: {state or 'unknown'}",
            }
        if upper in running_states or (progress is not None and progress < 100.0 and upper not in complete_states):
            return {
                "status": "running",
                **fields,
                "job_matches_current": job_matches_current,
                "message": "Printer job is still active.",
            }
        if started_seen and job_matches_current is True and upper in complete_states:
            return {
                "status": "complete",
                **fields,
                "job_matches_current": job_matches_current,
                "message": "Printer job completed before Vision handoff.",
            }
        if failure_code in {"BAMBU_CONNECTION_INFO_REQUIRED"}:
            return {"status": "failed", **fields, "job_matches_current": job_matches_current, "message": failure_code}
        return {
            "status": "waiting",
            **fields,
            "job_matches_current": job_matches_current,
            "message": "Waiting for the current printer job completion state.",
        }

    def _bound_printer(self, assignment):
        from device_bridges.printer_fleet.dispatch import bound_manager
        binding = self._paths
        manager = PrinterDeviceBridgeManager.from_devices_config(
            load_all_configs(binding.runtime_root / "configs", paths=binding),
            repo_root=binding.repository_root, paths=binding)
        return bound_manager(manager, assignment) if assignment else manager

    async def _read_specimen_printer_completion_status(self) -> dict[str, Any]:
        specimen = self._state.run_metadata.get("specimen_result") or {}
        manager = self._bound_printer(specimen.get("device_assignment"))
        return await asyncio.to_thread(
            manager.prepare,
            {
                "runtime_mode": "live",
                "health_only": True,
                "status_only": True,
                "skip_ftps_probe": True,
                "force_mqtt_refresh": True,
                "post_publish_observation": True,
            },
        )

    @classmethod
    def _completed_post_publish_status_from_specimen(
        cls,
        specimen_payload: dict[str, Any],
        expected_job_names: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        print_result = specimen_payload.get("print_result") if isinstance(specimen_payload.get("print_result"), dict) else {}
        post_publish = print_result.get("post_publish_status") if isinstance(print_result.get("post_publish_status"), dict) else {}
        status = str(post_publish.get("status") or "").strip().lower()
        if status != "completed" or post_publish.get("execution_verified") is not True:
            return {}
        observed_job = post_publish.get("job_name") or post_publish.get("file_name")
        if cls._printer_job_matches_expected(observed_job, expected_job_names) is not True:
            return {}
        complete_payload = compact_runtime_payload(post_publish)
        return {
            "schema": "specimen_printer_completion_wait.v1",
            "status": "complete",
            "source": "prepare_post_publish_status",
            "printer_path": specimen_payload.get("printer_path"),
            "poll_count": 0,
            "last_status": complete_payload,
            "samples": [complete_payload],
        }

    async def _await_specimen_printer_completion_before_vision(
        self,
        experiment_spec: dict[str, Any],
        specimen_payload: dict[str, Any],
    ) -> dict[str, Any]:
        if not self._specimen_printer_completion_wait_required(experiment_spec, specimen_payload):
            return {}
        expected_job_names = self._expected_specimen_printer_job_names(experiment_spec, specimen_payload)
        already_completed = self._completed_post_publish_status_from_specimen(specimen_payload, expected_job_names)
        assignment = specimen_payload.get("device_assignment")
        if assignment:
            from device_bridges.printer_fleet.dispatch import reconcile
            manager = self._bound_printer(assignment)
            def terminal(task_id):
                receipt = reconcile(manager, assignment, dict(printer_profile_id=assignment["printer_profile_id"],
                                    task_id=task_id, terminal=True))
                if receipt["status"] == "reconciliation_required":
                    raise ValueError("Printer task does not match assigned device")
        if already_completed:
            already_completed.update(run_id=self._state.run_id, loop_id=self._state.loop_count,
                                     specimen_id=experiment_spec.get("specimen_id"), completion_scope="printer_job_only",
                                     task_id=already_completed["last_status"].get("task_id"))
            if assignment:
                terminal(already_completed["last_status"].get("task_id"))
            await self._append_planning_message(
                {
                    "role": "printer_ai",
                    "content": "프린터 작업 완료가 시작 관측 단계에서 확인되었습니다. ActiveCam 검증을 진행합니다.",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "model": "specimen_agent",
                    "ok": True,
                    "printer_wait": already_completed,
                },
                event_type="planning_printer_completion_wait",
                message="Specimen printer completion was already observed during publish.",
            )
            return already_completed
        timeout_sec, poll_sec = self._printer_completion_wait_timing(experiment_spec, specimen_payload)
        from experiments.specimen_queue import PrinterMonitorInterrupted
        deadline = asyncio.get_running_loop().time() + timeout_sec
        print_result = specimen_payload.get("print_result") if isinstance(specimen_payload.get("print_result"), dict) else {}
        post_publish = print_result.get("post_publish_status") if isinstance(print_result.get("post_publish_status"), dict) else {}
        started_seen = bool(
            str(post_publish.get("status") or "").strip().lower() in {"running", "started", "printing"}
            and self._printer_job_matches_expected(post_publish.get("file_name") or post_publish.get("job_name"), expected_job_names) is True
        )
        bound_task_id = str(post_publish.get("task_id") or "") if started_seen else ""
        if assignment:
            from experiments.transfer_mass import job_id
            bound_task_id = job_id(specimen_payload) or bound_task_id
        polls = 0
        execution_scope = (self._state.run_id, self._state.loop_count)
        transient_failures = 0
        samples: list[dict[str, Any]] = []
        await self._append_planning_message(
            {
                "role": "printer_ai",
                "content": "Specimen Making Agent가 프린터 작업 완료를 확인한 뒤 Vision Agent로 넘깁니다.",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "model": "specimen_agent",
                "ok": True,
                "printer_wait": {"status": "started", "printer_path": specimen_payload.get("printer_path")},
            },
            event_type="planning_printer_completion_wait",
            message="Specimen printer completion wait started.",
        )
        while True:
            status_payload = await self._read_specimen_printer_completion_status()
            if execution_scope != (self._state.run_id, self._state.loop_count):
                raise RuntimeError("Printer completion belongs to a superseded run or cycle")
            classified = self._classify_specimen_printer_completion_status(
                status_payload,
                started_seen=started_seen,
                expected_job_names=expected_job_names,
            )
            observed_task_id = str(classified.get("task_id") or "")
            polls += 1
            if bound_task_id and observed_task_id != bound_task_id:
                if assignment and observed_task_id:
                    from types import SimpleNamespace
                    from device_bridges.printer_fleet.dispatch import fresh_state
                    if fresh_state(status_payload, SimpleNamespace(profile_id=assignment["printer_profile_id"])):
                        raise RuntimeError("Assigned printer task identity changed; reconcile before dispatch.")
                if classified.get("status") != "transient":
                    classified.update(status="stale_job", message="Printer task identity changed or disappeared; completion is not verified.")
            if classified.get("status") == "running" and classified.get("job_matches_current") is True:
                started_seen = True
                bound_task_id = bound_task_id or observed_task_id
                transient_failures = 0
            elif classified.get("status") in {"waiting", "stale_job", "complete"}:
                transient_failures = 0
            samples.append(compact_runtime_payload(classified))
            del samples[:-8]
            if classified.get("status") == "complete":
                if assignment:
                    terminal(bound_task_id)
                result = {
                    "schema": "specimen_printer_completion_wait.v1",
                    "status": "complete",
                    "run_id": execution_scope[0],
                    "loop_id": execution_scope[1],
                    "specimen_id": experiment_spec.get("specimen_id"),
                    "task_id": bound_task_id,
                    "completion_scope": "printer_job_only",
                    "printer_path": specimen_payload.get("printer_path"),
                    "poll_count": polls,
                    "last_status": compact_runtime_payload(classified),
                    "samples": samples[-8:],
                }
                await self._append_planning_message(
                    {
                        "role": "printer_ai",
                        "content": "프린터 작업 완료를 확인했습니다. ActiveCam 검증을 진행합니다.",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "model": "specimen_agent",
                        "ok": True,
                        "printer_wait": result,
                    },
                    event_type="planning_printer_completion_wait",
                    message="Specimen printer completion wait completed.",
                )
                return result
            if classified.get("status") == "transient":
                transient_failures += 1
                if transient_failures >= self.PRINTER_COMPLETION_TRANSIENT_FAILURE_LIMIT:
                    raise PrinterMonitorInterrupted(
                        "printer completion wait failed: transient printer communication did not recover "
                        f"after {transient_failures} attempts: {classified.get('message') or classified}"
                    )
                await asyncio.sleep(poll_sec)
                continue
            if classified.get("status") == "failed":
                raise RuntimeError(f"printer completion wait failed: {classified.get('message') or classified}")
            if asyncio.get_running_loop().time() >= deadline:
                # Preserve the existing print identity for the ordinary Resume
                # button. This never grants completion or submits a new job.
                if started_seen and bound_task_id:
                    self._state.run_metadata["printer_wait_recovery"] = {
                        "status": "ready", "task_id": bound_task_id,
                        "run_id": execution_scope[0], "loop_id": execution_scope[1],
                        "specimen_id": experiment_spec.get("specimen_id"),
                        "stop_after_this_cycle": False,
                        "reason": "printer_completion_timeout", "device_assignment": assignment,
                    }
                    self._state.stage = Stage.SPECIMEN
                    self._state.is_paused = True
                raise PrinterMonitorInterrupted(f"printer completion wait timed out: {classified.get('message') or classified}")
            await asyncio.sleep(poll_sec)

    @staticmethod
    def _apply_printer_completion_wait_to_specimen(
        specimen_payload: dict[str, Any],
        completion_wait: dict[str, Any],
    ) -> dict[str, Any]:
        updated = dict(specimen_payload)
        updated["printer_completion_wait"] = completion_wait
        updated["printer_completion_verified"] = True
        updated["autoejection_completion_verified"] = False
        report = dict(updated.get("fabrication_report")) if isinstance(updated.get("fabrication_report"), dict) else {}
        if report:
            outcome = dict(report.get("fabrication_outcome")) if isinstance(report.get("fabrication_outcome"), dict) else {}
            outcome.update(
                {
                    "status": "ready_for_vision",
                    "location": "a4_workspace",
                    "autoejection_status": "awaiting_vision_confirmation",
                    "print_completion_status": "complete",
                }
            )
            report["fabrication_outcome"] = outcome
            monitoring = dict(report.get("monitoring_plan")) if isinstance(report.get("monitoring_plan"), dict) else {}
            monitoring.update(
                {
                    "expected_location": "a4_workspace",
                    "observe_camera_after_print": True,
                    "active_cam_verification_required": True,
                }
            )
            report["monitoring_plan"] = monitoring
            updated["fabrication_report"] = report
        fabricated = dict(updated.get("specimen_fabricated")) if isinstance(updated.get("specimen_fabricated"), dict) else {}
        if fabricated:
            summary = dict(fabricated.get("fabrication_summary")) if isinstance(fabricated.get("fabrication_summary"), dict) else {}
            summary.update(
                {
                    "outcome_status": "ready_for_vision",
                    "location": "a4_workspace",
                    "autoejection_status": "awaiting_vision_confirmation",
                }
            )
            fabricated["fabrication_summary"] = summary
            updated["specimen_fabricated"] = fabricated
        agent_report = dict(updated.get("specimen_agent_report")) if isinstance(updated.get("specimen_agent_report"), dict) else {}
        if agent_report:
            completion = dict(agent_report.get("printer_completion")) if isinstance(agent_report.get("printer_completion"), dict) else {}
            completion.update({"status": "complete", "verified": True})
            agent_report["printer_completion"] = completion
            gate = dict(agent_report.get("autoejection_gate")) if isinstance(agent_report.get("autoejection_gate"), dict) else {}
            gate.update({"status": "awaiting_vision_confirmation", "vision_confirmation_required": True})
            agent_report["autoejection_gate"] = gate
            updated["specimen_agent_report"] = agent_report
        return updated
