"""Track the selected job, communication attempts and completion."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any
from orchestrator.langgraph_runtime import compact_runtime_payload
from orchestrator.state import Mode, Stage
from device_bridges.bambu_bridge import PrinterDeviceBridgeManager
from utils.config_loader import load_all_configs
from utils.specimen_execution import retains_part_on_bed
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
    ) -> tuple[float | None, float]:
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
            "remaining_min": progress_panel.get("remaining_min", job.get("remaining_min")),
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

    @staticmethod
    def _park_status(specimen, status):
        """Keep live faults visible without treating unchanged HMS history as a job failure."""
        if (specimen.get("existing_specimen") is not True or status.get("ok") is not True
                or not status.get("observation_only") or status.get("error_fields_observed") is not True
                or str(status.get("device_error")) != "0"):
            return status
        screen = status.get("device_screen") or {}
        health = screen.get("health") or {}
        prior = (specimen.get("device_screen") or {}).get("health") or {}
        history = health.get("hms")
        if (not history or history != prior.get("hms") or health.get("error") not in (0, "0", None)
                or health.get("fail_reason") not in (0, "0", None)
                or (health.get("err2") or {}).get("err_code") not in (0, "0", None)):
            return status
        try:
            published = datetime.fromisoformat(specimen["print_result"]["start"]["published_at"])
            if not all(datetime.strptime(item["ts_unix"], "%Y%m%d%H%M%S").date() < published.date()
                       for item in history):
                return status
        except (TypeError, KeyError, ValueError):
            return status
        # Project only the failure-code scan. Never mutate the telemetry or its history.
        return {**status, "device_screen": {**screen, "health": {**health, "hms": []}}}

    @classmethod
    def _existing_specimen_terminal(cls, specimen, status):
        """A fresh, bound FINISH is required both before placement and on confirmation."""
        from types import SimpleNamespace
        from device_bridges.printer_fleet.dispatch import fresh_state
        binding = specimen.get("device_assignment") or {}
        printer = binding.get("printer_profile_id")
        result = specimen.get("print_result") or {}
        post = result.get("post_publish_status") or {}
        task = str(post.get("task_id") or "")
        fields = cls._printer_completion_progress_fields(cls._park_status(specimen, status))
        name = cls._normalize_printer_job_name(post.get("file_name"))
        return bool(
            printer and fresh_state(status, SimpleNamespace(profile_id=printer))
            and not fields["failure_code"] and fields["state"].upper() in {"FINISH", "FINISHED"}
            and fields["state"].upper() == str(status.get("observed_job_state") or "").upper()
            and task and task == fields["task_id"] == str(status.get("observed_job_id") or "")
            and name and name == cls._normalize_printer_job_name(fields["job_name"])
            and name == cls._normalize_printer_job_name(status.get("observed_job_file_name"))
        )

    @classmethod
    def _park_hms_pending(cls, specimen, status):
        """Only allow another read. A subsequent unmodified report must pass the terminal check."""
        from types import SimpleNamespace
        from device_bridges.printer_fleet.dispatch import fresh_state
        health = (status.get("device_screen") or {}).get("health") or {}
        previous = (specimen.get("device_screen") or {}).get("health") or {}
        alerts = health.get("hms")
        if (not isinstance(alerts, list) or not alerts or alerts == previous.get("hms")
                or status.get("observation_only") is not True or status.get("error_fields_observed") is not True
                or str(status.get("device_error")) != "0" or status.get("failure_code")
                or health.get("error") not in (0, "0", None) or health.get("fail_reason") not in (0, "0", None)
                or (health.get("err2") or {}).get("err_code") not in (0, "0", None)):
            return False
        printer = (specimen.get("device_assignment") or {}).get("printer_profile_id")
        post = (specimen.get("print_result") or {}).get("post_publish_status") or {}
        fields = cls._printer_completion_progress_fields(status)
        name = cls._normalize_printer_job_name(post.get("file_name"))
        return bool(printer and fresh_state(status, SimpleNamespace(profile_id=printer))
                    and fields["state"].upper() in {"FINISH", "FINISHED"}
                    and fields["state"].upper() == str(status.get("observed_job_state") or "").upper()
                    and post.get("task_id") and str(post["task_id"]) == fields["task_id"] == str(status.get("observed_job_id"))
                    and name and name == cls._normalize_printer_job_name(fields["job_name"])
                    and name == cls._normalize_printer_job_name(status.get("observed_job_file_name")))

    @classmethod
    def _classify_specimen_printer_completion_status(
        cls,
        status_payload: dict[str, Any],
        *,
        started_seen: bool,
        expected_job_names: tuple[str, ...] = (),
        cooling_task_id: str = "",
    ) -> dict[str, Any]:
        fields = cls._printer_completion_progress_fields(status_payload)
        state = str(fields.get("state") or "").strip()
        upper = state.upper()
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
        if failure_code == "BAMBU_CONNECTION_INFO_REQUIRED":
            return {"status": "failed", **fields, "job_matches_current": job_matches_current, "message": failure_code}
        if (upper in {"PAUSE", "PAUSED"} and status_payload.get("park_cooling_active") is True
                and cooling_task_id and fields["task_id"] == cooling_task_id and job_matches_current is True):
            return {**fields, "status": "running", "failure_code": "", "job_matches_current": True,
                    "message": "Cooling the bed before lowering."}
        if (upper in {"PAUSE", "PAUSED"} or status_payload.get("failure_code") == "BAMBU_DEVICE_ERROR"
                or (status_payload.get("error_fields_observed") is True
                    and status_payload.get("device_error") not in (0, None, "", "0", "0x0", "0x00000000"))):
            return {"status": "attention", **fields, "job_matches_current": job_matches_current,
                    "message": f"Printer requires attention ({state}, {status_payload.get('device_error') or failure_code or 'paused'})."}
        if status_payload.get("ok") is False:
            return {"status": "transient", **fields, "job_matches_current": job_matches_current,
                    "message": failure_code or "Printer status is unavailable."}
        if upper in running_states:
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
        assignment = specimen.get("device_assignment")

        def read():
            # Profile loading and the MQTT read both perform blocking I/O.
            return self._bound_printer(assignment).prepare({
                "runtime_mode": "live",
                "health_only": True,
                "status_only": True,
                "skip_ftps_probe": True,
                "force_mqtt_refresh": True,
                "post_publish_observation": True,
            })

        return await asyncio.to_thread(read)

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
        supplied = experiment_spec.get("existing_specimen") is True
        retained = bool((specimen_payload.get("print_result") or {}).get("support_free_trial"))
        if supplied:
            result = specimen_payload.get("print_result") or {}
            post = result.get("post_publish_status") or {}
            if not (self._state.mode == Mode.LIVE and assignment and assignment.get("printer_profile_id")
                    == experiment_spec.get("printer_profile_id") and result.get("existing_specimen") is True
                    and result.get("post_print_action") == "lower_bed" and result.get("print_body_skipped") is True
                    and result.get("published") is True and post.get("status") == "running" and post.get("task_id")
                    and self._printer_job_matches_expected(post.get("file_name"), expected_job_names) is True):
                raise ValueError("Missing the running bed-lowering job for the assigned printer.")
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
        deadline = None if timeout_sec is None else asyncio.get_running_loop().time() + timeout_sec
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
        pending_park_reports = 0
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
        from app import device_recovery
        if (assignment and started_seen and bound_task_id and not supplied and not getattr(self, "_printer_watch_owner", None)
                and not self._state.run_metadata.get("printer_wait_recovery")):
            await device_recovery.arm(self, specimen=specimen_payload)
        reconnects = 0
        finish_after_gap = bool(getattr(self, "_restored_observation", False))
        while True:
            try:
                status_payload = await self._read_specimen_printer_completion_status()
            except OSError as exc:
                if isinstance(exc, (FileNotFoundError, PermissionError)):
                    raise
                # A dropped read uses the same retry budget as a missing report.
                # Never retry publication or accept a task ID from a failed read.
                status_payload = {"ok": False, "status": "communication_timeout",
                                  "failure_code": type(exc).__name__}
            if execution_scope != (self._state.run_id, self._state.loop_count):
                raise RuntimeError("Printer completion belongs to a superseded run or cycle")
            classified = self._classify_specimen_printer_completion_status(
                self._park_status(specimen_payload, status_payload) if supplied else status_payload,
                started_seen=started_seen,
                expected_job_names=expected_job_names,
                cooling_task_id=bound_task_id if print_result.get("monitored_park") else "",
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
            if reconnects and classified["status"] in {"running", "complete"}:
                if device_recovery.matches(status_payload, assignment, bound_task_id, classified):
                    device_recovery.report_connection(self, assignment, bound_task_id, reconnects, "recovered")
                    reconnects = 0
                    finish_after_gap = True
                else:
                    classified.update(status="stale_job", message="Waiting for a fresh report from the assigned printer.")
            if classified.get("status") == "running" and classified.get("job_matches_current") is True:
                started_seen = True
                bound_task_id = bound_task_id or observed_task_id
                transient_failures = 0
                finish_after_gap = False
            progress = getattr(self, "_workcell_progress", None)
            if (progress and classified.get("status") == "running" and bound_task_id
                    and bound_task_id == observed_task_id):
                progress(classified)
            failure = getattr(self, "_workcell_failure", None)
            if (failure and started_seen and bound_task_id and observed_task_id == bound_task_id
                    and str(classified.get("state")).upper() in {"FAILED", "FAIL"}):
                failure(classified)
            samples.append(compact_runtime_payload(classified))
            del samples[:-8]
            if classified.get("status") == "complete":
                if retained and not self._existing_specimen_terminal(specimen_payload, status_payload):
                    raise ValueError("Retained print completion not verified on the assigned printer.")
                if supplied and not self._existing_specimen_terminal(specimen_payload, status_payload):
                    pending_park_reports += 1
                    if (pending_park_reports < self.PRINTER_COMPLETION_TRANSIENT_FAILURE_LIMIT
                            and (deadline is None or asyncio.get_running_loop().time() < deadline)
                            and self._park_hms_pending(specimen_payload, status_payload)):
                        samples[-1] = {**samples[-1], "status": "waiting_for_clear_status",
                                       "message": "Waiting for the assigned bed-lowering job to finish."}
                        await asyncio.sleep(poll_sec)
                        continue
                    review = experiment_spec.get("workcell_transfer_review") or {}
                    if review.get("pickup_sequence") == "staged_before_start":
                        raise ValueError("Bed-lowering completion not verified on the assigned printer.")
                    raise ValueError("Empty-bed completion not verified on the assigned printer.")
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
                    **({"existing_specimen": True} if supplied else {}),
                    **({"printer_profile_id": assignment["printer_profile_id"]} if supplied or retained else {}),
                    "printer_path": specimen_payload.get("printer_path"),
                    "poll_count": polls,
                    **({"finish_after_gap": True} if finish_after_gap else {}),
                    "last_status": compact_runtime_payload(classified),
                    "samples": samples[-8:],
                }
                await self._append_planning_message(
                    {
                        "role": "printer_ai",
                        "content": ("미출력 하강을 완료했습니다. 이송 작업의 손목 카메라로 픽업 위치를 관측합니다."
                                    if supplied else "프린터 작업 완료를 확인했습니다. ActiveCam 검증을 진행합니다."),
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "model": "specimen_agent",
                        "ok": True,
                        "printer_wait": result,
                    },
                    event_type="planning_printer_completion_wait",
                    message="Specimen printer completion wait completed.",
                )
                return result
            status = classified["status"]
            if status == "failed":
                raise RuntimeError(f"printer completion wait failed: {classified.get('message') or classified}")
            # An old progress value alone does not prove this job is still running.
            # Use the existing consecutive communication failure allowance for
            # unidentified / missing reports, independently of time spent printing.
            reason = ""
            detail = classified.get("message") or status
            if status == "attention":
                reason = "printer_attention_required"
            elif status != "running" or classified.get("job_matches_current") is not True:
                transient_failures += 1
                if transient_failures >= self.PRINTER_COMPLETION_TRANSIENT_FAILURE_LIMIT:
                    reason = "printer_observation_lost"
                    detail = ("printer completion wait failed: transient printer communication did not recover "
                              f"after {transient_failures} attempts: {detail}")
            if not reason and deadline is not None and asyncio.get_running_loop().time() >= deadline:
                reason = "printer_completion_timeout"
                detail = f"printer completion wait timed out: {detail}"
            if (reason == "printer_observation_lost" and status == "transient"
                    and assignment and started_seen and bound_task_id and not supplied
                    and self._is_transient_printer_communication_issue(status_payload)):
                delay = device_recovery.retry_delay(self, specimen_payload, experiment_spec, bound_task_id, reconnects+1)
                if delay and (deadline is None or asyncio.get_running_loop().time() + delay < deadline):
                    reconnects += 1
                    device_recovery.report_connection(self, assignment, bound_task_id, reconnects, "reconnecting")
                    await asyncio.sleep(delay)
                    if device_recovery.retry_delay(self, specimen_payload, experiment_spec, bound_task_id, reconnects):
                        continue
            if reason:
                if reconnects:
                    device_recovery.report_connection(self, assignment, bound_task_id, reconnects, "held")
                # Resume can only observe the original job. Never infer completion
                # or resubmit an interrupted print.
                if started_seen and bound_task_id:
                    self._state.run_metadata["printer_wait_recovery"] = {
                        "status": "ready", "task_id": bound_task_id,
                        "run_id": execution_scope[0], "loop_id": execution_scope[1],
                        "specimen_id": experiment_spec.get("specimen_id"),
                        "stop_after_this_cycle": False,
                        "reason": reason, "device_assignment": assignment,
                    }
                    self._state.stage = Stage.SPECIMEN
                    self._state.is_paused = True
                raise PrinterMonitorInterrupted(detail)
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
        retained = retains_part_on_bed(updated)
        location = "printer_bed" if retained else "a4_workspace"
        ejection = "not_requested" if retained else "awaiting_vision_confirmation"
        report = dict(updated.get("fabrication_report")) if isinstance(updated.get("fabrication_report"), dict) else {}
        if report:
            outcome = dict(report.get("fabrication_outcome")) if isinstance(report.get("fabrication_outcome"), dict) else {}
            outcome.update(
                {
                    "status": "ready_for_vision",
                    "location": location,
                    "autoejection_status": ejection,
                    "print_completion_status": "complete",
                }
            )
            report["fabrication_outcome"] = outcome
            monitoring = dict(report.get("monitoring_plan")) if isinstance(report.get("monitoring_plan"), dict) else {}
            monitoring.update(
                {
                    "expected_location": location,
                    "observe_camera_after_print": True,
                    "active_cam_verification_required": not retained,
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
                    "location": location,
                    "autoejection_status": ejection,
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
            gate.update({"status": ejection, "vision_confirmation_required": not retained})
            agent_report["autoejection_gate"] = gate
            updated["specimen_agent_report"] = agent_report
        return updated
