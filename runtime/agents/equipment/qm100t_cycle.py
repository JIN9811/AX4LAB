"""QM100T inputs and Windows measurement/result checks for the existing Equipment Skill Flow."""
from copy import deepcopy
from decimal import Decimal
import hashlib
from hashlib import sha256
from pathlib import Path
from statistics import median
import asyncio
import math
import re
import time

from pydantic import BaseModel, ConfigDict, Field
from agents.base_agent import AgentResult
from utils.equipment_runtime_service import QM_PREPARATION_PROGRAMS
from utils.equipment_skill_runtime import canonical_sha256

from utils.equipment_profiles import LEGACY_QM_PROFILE_ID as PROFILE
VERSION = "0.5.0"
from device_bridges.lab_equipment.modules.qm100t_branches import BRANCH_TARGETS
ORDER = tuple("qm100t_" + key for key in (
    "prepare_specimen", "select_return_3", "return_3", "observe_start_flash", "set_speed_range",
    "zero_before_start", "start", "monitor", "await_auto_return", "select_return_2",
    "return_2", "collect_raw", "next_specimen"))


class QMInterlock(ValueError):
    def __init__(self, code, message, evidence=None):
        super().__init__(message)
        self.code = code
        self.evidence = evidence or {}
        self.recovery = {}


class TrialParameters(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    x_mm: float = Field(gt=0, le=10000)
    y_mm: float = Field(gt=0, le=10000)
    z_mm: float = Field(gt=0, le=10000)
    end_displacement_mm: float = Field(gt=0, le=10000)
    speed_mm_min: float = Field(ge=.1, le=600)
    load_range_kgf: int


def trial_values(parameters, test_no):
    p = TrialParameters.model_validate(parameters).model_dump()
    if p["end_displacement_mm"] > p["z_mm"] or p["load_range_kgf"] not in (2000, 5000, 10000):
        raise ValueError("Displacement or load range is invalid")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", test_no):
        raise ValueError("A compatible AX4LAB trial ID is required")
    # Preserve archived identities while avoiding instrument-side truncation.
    if len(test_no) > 30:
        test_no = "E-" + sha256(test_no.encode("ascii")).hexdigest()[:16]
    fields = dict(x="x_mm", y="y_mm", z="z_mm", end_disp="end_displacement_mm",
                  speed="speed_mm_min", load_range_kgf="load_range_kgf")
    result = {key: format(Decimal(str(p[name])).normalize(), "f") for key, name in fields.items()}
    if any(len(value) > 16 for value in result.values()):
        raise ValueError("Trial values exceed instrument precision")
    return {**result, "size":result["x"]+"×"+result["y"], "test_no":test_no, "sample_no":"0"}


def flow_digest(flow):
    return canonical_sha256(flow)


def planned_trial(state, spec, trial):
    """Bind reviewed inputs to a stable per-specimen RAW identity, without granting execution."""
    if (not isinstance(trial, dict) or not trial.get("profile_id")
            or trial["profile_id"] != spec.get("equipment_profile_id")
            or trial.get("confirmed") is not True
            or not re.fullmatch(r"[0-9a-f]{64}", str(trial.get("flow_digest") or ""))):
        raise ValueError("Review the selected QM100T profile and process")
    params = TrialParameters.model_validate(trial.get("parameters")).model_dump()
    if [params[k] for k in ("x_mm", "y_mm", "z_mm")] != list(spec.get("specimen_size_mm") or []):
        raise ValueError("QM100T dimensions differ from the design. Review the trial again.")
    if not state.run_id or not spec.get("specimen_id"):
        raise ValueError("QM100T requires a run and specimen identity")
    key = canonical_sha256([state.run_id, state.experiment_id, spec["specimen_id"], trial["profile_id"]])
    number = "E-" + key[:20]
    trial_values(params, number)
    return {"profile_id":trial["profile_id"], "parameters":params, "confirmed":True,
            "test_no":number, "flow_digest":trial["flow_digest"]}


def stop_version_for_step(step):
    return "0.5.3" if step in {"qm100t_return_3", "qm100t_observe_start_flash",
        "qm100t_await_auto_return", "qm100t_select_return_2", "qm100t_return_2"} else "0.5.2"


def check_flow(flow):
    if tuple(b["id"] for b in flow["blocks"]) != ORDER:
        raise ValueError("The QM100T process has changed")
    for b in flow["blocks"]:
        supported_versions = set(QM_PREPARATION_PROGRAMS) if b["id"] == ORDER[0] else {VERSION}
        if b["id"] == "qm100t_set_speed_range":
            supported_versions.update({"0.5.1", "0.5.2", "0.5.3"})
        if b["id"] == "qm100t_monitor":
            supported_versions.add("0.5.1")
        if b["id"] == "qm100t_observe_start_flash":
            supported_versions.update({"0.5.1", "0.5.2", "0.5.3"})
        if b["id"] in {"qm100t_start", "qm100t_select_return_3", "qm100t_return_3",
                       "qm100t_select_return_2", "qm100t_return_2"}:
            supported_versions.add("0.5.1")
        if b["id"] == "qm100t_select_return_2":
            supported_versions.add("0.5.2")
        if (b["skill"].get("skill_id") != b["id"]
                or b["skill"].get("skill_version") not in supported_versions):
            raise ValueError("The QM100T process requires its reviewed Skill versions")
        allowed = BRANCH_TARGETS.get(b["id"], ())
        if any(branch.get("condition") != "qm_no_contact" or branch.get("target") not in allowed
               for branch in b.get("branches", [])):
            raise ValueError("QM 미접촉 분기는 시험 감시 → 복귀 2 또는 종료로 연결해야 합니다.")
    monitor = flow["blocks"][7].get("branches", [])
    ending = flow["blocks"][10].get("branches", [])
    if (any(b.get("enabled", True) and b["target"] == "qm100t_select_return_2" for b in monitor)
            and not any(b.get("enabled", True) and b["target"] == "__stopped__" for b in ending)):
        raise ValueError("복귀 2의 미접촉 분기를 '결과 없이 종료'에 연결하세요.")


def _csv_export(csv, ids, values, started, *, parsed=None):
    """Use the same trial and original-file contract at both ends of a handoff."""
    expected_status = "verified_complete" if parsed is not None else "data_ready"
    record = csv.get("data_acquisition") or {}
    artifacts = [a for a in csv.get("output_artifacts", []) if a.get("kind") == "utm_csv"]
    expected = dict(run_id=ids["run_id"], specimen_id=ids["specimen_id"],
                    test_no=values["test_no"], sample_no=values["sample_no"])
    path = record.get("linux_path")
    if (csv.get("ok") is not True or csv.get("status") != expected_status or not path
            or csv.get("result_file") != path or csv.get("utm_csv_path") != path
            or record.get("identity_source") != "qm_exact_filename_and_local_sha256"
            or record.get("not_before_unix") != started or record.get("test_type") != "Compression"
            or len(artifacts) != 1 or not record.get("artifact_id")
            or any(row.get(k) != v for row in (record, artifacts[0]) for k,v in expected.items())
            or any(row.get(k, v) != v for row in (csv, record, artifacts[0]) for k,v in ids.items())):
        raise ValueError("QM CSV identity does not match the current trial")
    artifact = artifacts[0]
    if parsed is None:
        with Path(path).open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
    else:
        # Use the parser's byte digest as well as the fingerprint taken on
        # entry. Re-hashing another file after parsing cannot prove provenance.
        fingerprint = parsed.get("fingerprint") or {}
        digest = parsed.get("sha256")
        if (parsed.get("parser_id") != "analysis.parsers.lab_equipment_utm_csv"
                or parsed.get("ok") is not True or fingerprint.get("exists") is not True
                or not digest or fingerprint.get("sha256") != digest
                or not path == parsed.get("path") == fingerprint.get("path")
                or record.get("sha256", digest) != digest):
            raise ValueError("QM parser input differs from the collected CSV")
    if (artifact.get("artifact_id") != record["artifact_id"] or artifact.get("local_path") != path
            or not artifact.get("local_parse_ok") or digest != artifact.get("remote_sha256")
            or digest != artifact.get("sha256")):
        raise ValueError("QM CSV evidence changed before handoff")
    return dict(**ids, artifact_id=record["artifact_id"], path=path, sha256=digest, validated=True)


def analysis_export(state, result, parsed):
    """Bind a completed QM collection to the actual parser input. Other devices
    continue to use their own handoff contracts.
    """
    record = result.get("data_acquisition") or {}
    if (result.get("tool") != "equipment.pyautogui.collect_qm_raw_csv"
            and not (isinstance(record, dict) and record.get("identity_source") == "qm_exact_filename_and_local_sha256")):
        return None
    from utils.utm_clear_cycle import scope
    spec = state.current_experiment_spec
    trial = spec["qm100t_trial"]
    if planned_trial(state, spec, trial) != trial:
        raise ValueError("QM trial differs from the reviewed specimen")
    values = trial_values(trial["parameters"], trial["test_no"])
    identity = result.get("identity") or {}
    ids = scope(state)
    started = record["not_before_unix"]
    if (type(started) not in (int, float) or not math.isfinite(started) or started <= 0
            or result.get("synthetic") or result.get("failure_code")
            or any(result.get(k) != v for k, v in ids.items())
            or any(identity.get(k) != values[k] for k in ("test_no", "sample_no"))):
        raise ValueError("QM analysis requires the original completed trial")
    export = _csv_export(result, ids, values, started, parsed=parsed)
    for field in ("utm_data_ready", "equipment_handoff"):
        packet = result[field]
        if (any(packet.get(k) != v for k, v in export.items())
                or packet.get("validated") is not True
                or not packet.get("linux_path") == packet.get("result_file") == export["path"]):
            raise ValueError("QM measurement differs from the Equipment handoff")
    if result["utm_data_ready"].get("status") != "ready" or result["equipment_handoff"].get("ready_for_analysis") is not True:
        raise ValueError("QM measurement handoff is incomplete")
    return export


class Cycle:
    def __init__(self, state, flow, reader, store, cancelled):
        check_flow(flow)
        self.profile_id = flow.get("profile_id") or PROFILE
        if not callable(reader):
            raise ValueError("QM Windows 계측 연결을 확인하세요.")
        trial = state.current_experiment_spec.get("qm100t_trial") or {}
        self.values = trial_values(trial.get("parameters"), trial.get("test_no", ""))
        if trial.get("flow_digest") != flow_digest(flow) or trial.get("confirmed") is not True:
            raise ValueError("Review the current QM100T process and parameters")
        self.state, self.reader, self.store, self.cancelled = state, reader, store, cancelled
        self.scope = canonical_sha256(trial)
        self.session = None
        self.approach = None
        self.started = None
        self.csv = None
        self.motion_pending = False
        self.pending_skill = None
        self.contact_started = None
        self.contact_samples = []
        self.contact_confirmed = False
        self.completed = []
        self.returned_position = None
        self.no_contact_exit = False
        self.return_requests = {}
        self.return_retries = set()

    def current(self):
        if self.cancelled and self.cancelled():
            raise ValueError("QM100T execution was cancelled")
        if canonical_sha256(self.state.current_experiment_spec.get("qm100t_trial")) != self.scope:
            raise ValueError("QM100T parameters changed during execution")

    async def notify_platen_returned(self, callback, *, workflow_id, registry_root, worker):
        """Publish only a completed physical return. CSV and review remain independent."""
        from agents.equipment.qm_collection_resume import verify_tail
        from utils.utm_clear_cycle import scope

        state = self.state
        metadata = state.run_metadata
        identity = scope(state)
        restart = metadata.get("equipment_explicit_restart") or {}
        if (not workflow_id or not identity["run_id"] or not identity["specimen_id"]
                or state.mode.value != "live" or state.current_experiment_spec.get("qm100t_retry")
                or (restart.get("run_id") == state.run_id and restart.get("loop_id") == state.loop_count)
                or metadata.get("equipment_selection_retry")
                or any(getattr(state, flag, False) for flag in (
                    "is_paused", "stop_requested", "safe_stop_requested", "emergency_stop_requested"))
                or tuple(self.completed) != ORDER[:11] or self.no_contact_exit or not self.contact_confirmed
                or self.motion_pending or self.csv is not None
                or not all(type(v) in (int, float) and math.isfinite(v)
                           for v in (self.started, self.approach, self.returned_position))
                or self.started <= 0 or self.returned_position >= self.approach - .1):
            return None
        root = Path(registry_root)
        if root.name != "equipment_skills":
            return None
        try:
            programs = verify_tail(root.parent, worker, self.profile_id)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            # The normal serial workflow still owns validation and any failure.
            return None
        self.current()
        await callback(dict(**identity, workflow_id=workflow_id, test_no=self.values["test_no"],
                            sample_no=self.values["sample_no"], started=self.started, physical_contact=True,
                            approach=self.approach, position=self.returned_position))
        return programs

    def terminal_handoff(self):
        from utils.utm_clear_cycle import scope
        self.current()
        ids = scope(self.state)
        if (tuple(self.completed) != ORDER or self.no_contact_exit or not self.contact_confirmed
                or self.motion_pending or self.started is None or not math.isfinite(self.started)
                or self.approach is None or self.returned_position is None
                or not math.isfinite(self.returned_position) or not math.isfinite(self.approach)
                or not self.returned_position < self.approach - .1):
            raise ValueError("Incomplete QM cycle or return evidence")
        csv = self.csv or {}
        export = _csv_export(csv, ids, self.values, self.started)
        path = export["path"]
        packet = dict(**export, schema="utm_data_ready.v1", status="ready", linux_path=path, result_file=path)
        return dict(equipment_result={**csv, **ids, "status":"verified_complete"},
                    utm_data_ready=packet, handoff_packet=packet, raw_data_export=export,
                    equipment_handoff={**packet, "status":"ready_for_analysis", "ready_for_analysis":True,
                                       "next_trial_requires_new_run":True},
                    handoff_eligibility={"eligible":True},
                    next_specimen_readiness={"clearance_restored":True, "next_test_completed":True})

    async def read(self):
        if not callable(self.reader):
            raise ValueError("QM Windows 계측 연결을 확인하세요.")
        try:
            result = await asyncio.to_thread(self.reader)
        except Exception as exc:
            raise ValueError("QM Windows 계측 응답을 받을 수 없습니다.") from exc
        m = result.get("measurement") or {}
        self.measurement_evidence = {"source": m.get("source"), "session_id": m.get("session_id"),
            "received_at": m.get("received_at"), "failure_code": result.get("failure_code"),
            "message": result.get("message")}
        stamp = m.get("received_at")
        session = m.get("session_id")
        if (result.get("ok") is not True or m.get("valid") is not True
                or m.get("source") not in {"windows_native", "serial_auxiliary"} or not session
                or (self.session is not None and self.session != session)
                or type(stamp) not in (int, float) or not 0 <= time.time()-stamp <= 2.):
            raise ValueError("Fresh QM Windows measurement is required")
        units = m.get("units") or {}
        if units.get("disp2") != "mm" or units.get("disp1") != "mm" or units.get("load") != "kgf":
            raise ValueError("QM Windows measurement units are unconfirmed")
        if not all(type(m.get("values", {}).get(k)) in (int, float) and math.isfinite(m["values"][k])
                   for k in ("disp2", "disp1", "load")):
            raise ValueError("QM Windows values are invalid")
        self.session = session
        # The physical guards and trial CSV always use the unmodified readings.
        zero = getattr(self, "load_zero", None)
        if zero and zero["stream"] != self._stream(m):
            self.load_zero = None
            getattr(self.state, "run_metadata", {}).pop("qm_load_zero", None)
        elif zero:
            corrected = m["values"]["load"] - zero["offset_kgf"]
            self.measurement_evidence.update(raw_load_kgf=m["values"]["load"], load_above_zero_kgf=corrected)
            zero.update(raw_load_kgf=m["values"]["load"], load_above_zero_kgf=corrected, sampled_at=stamp)
        return m

    @staticmethod
    def _stream(m):
        return [m.get(k) for k in ("source", "session_id", "serial_session_id", "serial_device_id")]

    async def settled(self, after, *, target=None, stable_s=.3, timeout_s=120):
        # Three new stable frames confirm that motion has stopped. Calibration
        # remains a separate requirement for any robot-clearance authorization.
        until, samples = time.monotonic()+timeout_s, []
        while time.monotonic()<until:
            self.current()
            m=await self.read()
            if m["received_at"]>after:
                position=m["values"]["disp2"]
                if target is None or abs(position-target)<=.1:
                    if samples and abs(position-samples[0][1])>.05:
                        samples=[]
                    if not samples or m["received_at"]>samples[-1][0]:
                        samples.append((m["received_at"],position))
                    if len(samples)>=3 and samples[-1][0]-samples[0][0]>=stable_s:
                        return position
                else:
                    samples=[]
            await asyncio.sleep(.1)
        raise ValueError("QM return did not settle within the timeout")

    async def wait_zero(self, after, *, timeout_s=5., stable_s=.3):
        """Wait for the already-issued Zero to take effect; never dispatch it again."""
        self.load_zero = None
        getattr(self.state, "run_metadata", {}).pop("qm_load_zero", None)
        started, samples, readings, last = time.monotonic(), [], 0, None
        while time.monotonic()-started < timeout_s:
            self.current()
            m = await self.read()
            readings += 1
            last = {key: deepcopy(m.get(key)) for key in
                    ("source", "session_id", "serial_session_id", "serial_device_id", "received_at", "values", "units")}
            stamp = m["received_at"]
            if stamp > after:
                if self.approach is None or abs(m["values"]["disp2"]-self.approach) > .1:
                    raise QMInterlock("QM_ZERO_POSITION_CHANGED", "QM approach position changed during zero verification",
                                      {"last_measurement": last, "approach_mm": self.approach})
                if m["units"].get("load") == "kgf" and abs(m["values"]["load"]) <= .1:
                    if not samples or stamp > samples[-1]["received_at"]:
                        samples.append(last)
                    if len(samples) >= 3 and samples[-1]["received_at"]-samples[0]["received_at"] >= stable_s:
                        recent = samples[-3:]
                        if all(self._stream(s) == self._stream(last) for s in recent):
                            self.load_zero = dict(profile_id=self.profile_id, stream=self._stream(last),
                                test_no=self.values["test_no"], calibrated_at=stamp,
                                offset_kgf=median(s["values"]["load"] for s in recent))
                            if hasattr(self.state, "run_metadata"):
                                self.state.run_metadata["qm_load_zero"] = self.load_zero
                        return {"verified": True, "elapsed_s": time.monotonic()-started,
                                **({"calibration": dict(self.load_zero)} if self.load_zero else {}),
                                "read_count": readings, "samples": samples[-3:],
                                "load_tolerance_kgf": .1, "timeout_s": timeout_s}
                else:
                    samples = []
            await asyncio.sleep(.1)
        raise QMInterlock("QM_ZERO_NOT_CONFIRMED", "QM zero did not stabilize within 5 seconds",
                          {"last_measurement": last, "read_count": readings, "timeout_s": timeout_s,
                           "elapsed_s": time.monotonic()-started, "load_tolerance_kgf": .1})

    def check_contact(self, measurement):
        if self.contact_confirmed:
            return
        load = measurement["values"]["load"]
        stamp = measurement["received_at"]
        if measurement["units"].get("load") != "kgf":
            raise QMInterlock("QM_MEASUREMENT_UNAVAILABLE", "QM 하중 단위를 확인할 수 없어 정지합니다.")
        # Require sustained load beyond the same 0.1 kgf tolerance used by
        # the zero check. A single noisy frame must not defeat this guard.
        if load > .1:
            if not self.contact_samples or stamp > self.contact_samples[-1]:
                self.contact_samples.append(stamp)
            if len(self.contact_samples) >= 3 and stamp-self.contact_samples[0] >= .3:
                self.contact_confirmed = True
                return
        else:
            self.contact_samples = []
        travel = max(0., measurement["values"]["disp2"]-self.approach)
        limit = min(10., float(self.values["end_disp"]))
        elapsed = time.monotonic()-self.contact_started
        deadline = limit/float(self.values["speed"])*60+10
        if travel >= limit-1e-6 or elapsed >= deadline:
            raise QMInterlock("QM_SPECIMEN_NO_CONTACT",
                f"시편 미접촉: 무부하 이동 {travel:.2f} mm / 한도 {limit:g} mm. "
                "정지 후 시편과 하중 센서를 확인하고 새 시험으로 시작하세요.",
                {"travel_mm": travel, "limit_mm": limit, "load_kgf": load,
                 "absolute_mm": measurement["values"]["disp2"], "elapsed_s": elapsed})

    async def watch_readonly_skill(self, agent, ctx, request):
        # These Skills only observe the screen. Serial or Windows measurements
        # remain available while the remote image waits are pending.
        self.pending_skill = asyncio.create_task(agent._run_equipment_skill(self.state, ctx, request))
        while True:
            done, _ = await asyncio.wait({self.pending_skill}, timeout=.1)
            self.current()
            try:
                measurement = await self.read()
            except ValueError as exc:
                raise QMInterlock("QM_MEASUREMENT_UNAVAILABLE",
                    "QM 위치·하중 수신을 확인할 수 없어 정지합니다.",
                    {"reason":str(exc), "measurement":getattr(self, "measurement_evidence", {})}) from exc
            if request["skill_id"] == "qm100t_monitor":
                self.check_contact(measurement)
            if done:
                result = await self.pending_skill
                self.pending_skill = None
                return result

    async def repeat_return_once(self, agent, ctx, request):
        """Retry only the same registered return, after motion has settled."""
        key = request["skill_id"]
        if key not in {"qm100t_return_3", "qm100t_return_2"} or key in self.return_retries:
            return False
        await self.settled(time.time(), stable_s=3, timeout_s=600)
        reading = await self.read()
        if reading["units"].get("load") != "kgf" or abs(reading["values"]["load"]) > .1:
            raise ValueError("복귀 재시도 전에 무부하 상태를 확인할 수 없습니다.")
        self.return_retries.add(key)
        self.motion_pending = True
        result = await agent._run_equipment_skill(self.state, ctx, {
            **request, "sequence_id": request["sequence_id"] + "-return-retry-1",
            "runtime_context": self.values, "auto_recover": False})
        if not result.success:
            raise ValueError(result.summary)
        await self.settled(time.time(), stable_s=3, timeout_s=600)
        return True

    async def run(self, agent, ctx, request):
        key=request["skill_id"]
        from agents.equipment import qm_collection_resume
        sequence_id=qm_collection_resume.claim_sequence(self,request)
        record,owned=self.store.claim_dispatch(run_id=self.state.run_id,
            specimen_id=self.state.current_experiment_spec["specimen_id"],
            sequence_id=sequence_id, profile_id=self.profile_id, mode="live",
            command={"program_id":key, "trial":self.scope})
        from agents.equipment import qm_pointer
        if not owned and key==ORDER[0] and qm_pointer.current(self.state):
            record = qm_pointer.reclaim(self,request,record)
        elif not owned:
            retry = self.state.current_experiment_spec.get("qm100t_retry") or {}
            if key != ORDER[0] or retry.get("execution_id") != record["execution_id"]:
                raise ValueError("This QM trial step already has a dispatch receipt; reconcile before repeating")
            if (retry.get("skill_version") != request.get("version")
                    or retry["receipt"]["worker_id"] != request.get("_qm_worker")):
                raise ValueError("The QM retry must use the rejected Skill revision and worker")
            reclaim = (self.store.reclaim_preparation_form_failure
                       if retry.get('recovery_kind') == 'form_open' else self.store.reclaim_pre_action_rejection)
            record = reclaim(record["execution_id"],
                expected_updated_at=retry["expected_updated_at"],
                command_digest=retry["command_digest"], receipt=retry["receipt"])
        try:
            self.current()
            try:
                m=await self.read()
            except ValueError as exc:
                raise QMInterlock("QM_MEASUREMENT_UNAVAILABLE", str(exc),
                    {"measurement":getattr(self, "measurement_evidence", {})}) from exc
            if key in ("qm100t_set_speed_range","qm100t_zero_before_start","qm100t_start"):
                if self.approach is None or abs(m["values"]["disp2"]-self.approach)>.1:
                    raise ValueError("QM approach position changed")
            if key=="qm100t_start":
                self.check_range(m)
                if m["units"].get("load")!="kgf" or abs(m["values"]["load"])>.1:
                    raise ValueError("QM load zero is unconfirmed")
                self.contact_started = time.monotonic()
            if getattr(self, "no_contact_exit", False):
                if key in {"qm100t_select_return_2", "qm100t_return_2"}:
                    if m["units"].get("load") != "kgf" or abs(m["values"]["load"]) > .1:
                        raise ValueError("미접촉 복귀 전에 무부하 상태를 확인할 수 없습니다.")
                else:
                    raise ValueError("미접촉 시험은 복귀 2와 결과 없는 종료만 진행할 수 있습니다.")
            if key == "qm100t_observe_start_flash":
                # Preset 3 can take minutes to reach. Every position change
                # restarts the quiet period; blinking is checked after arrival.
                await self.settled(time.time(), stable_s=3, timeout_s=600)
            if key in {"qm100t_return_3", "qm100t_start", "qm100t_return_2"}:
                self.motion_pending = True
            req={**request,"runtime_context":self.values,"auto_recover":False}
            if key in {"qm100t_monitor", "qm100t_observe_start_flash", "qm100t_await_auto_return"}:
                result=await self.watch_readonly_skill(agent,ctx,req)
            else:
                result=await agent._run_equipment_skill(self.state,ctx,req)
            if (not result.success and key == "qm100t_observe_start_flash"
                    and getattr(self, "return_requests", {}).get("qm100t_return_3")):
                if await self.repeat_return_once(agent, ctx, self.return_requests["qm100t_return_3"]):
                    result = await self.watch_readonly_skill(agent, ctx, {
                        **req, "sequence_id": req["sequence_id"] + "-after-return-retry-1"})
            if not result.success:
                raise ValueError(result.summary)
            if key == "qm100t_return_3":
                self.return_requests[key] = dict(req)
            self.current()
            stamp=time.time()
            zero_verification = None
            if key=="qm100t_observe_start_flash":
                self.approach=await self.settled(stamp)
                self.motion_pending = False
            elif key=="qm100t_set_speed_range":
                await self.fresh(stamp)
                self.check_range(await self.read())
            elif key=="qm100t_zero_before_start":
                zero_verification = await self.wait_zero(stamp)
                result.data["qm_zero_verification"] = zero_verification
            elif key=="qm100t_start":
                raw=result.data.get("tool_results",[])[-1]["result"]
                self.started=raw.get("worker_started_at_unix")
                if type(self.started) not in (int,float) or not math.isfinite(self.started):
                    raise ValueError("QM worker start timestamp is missing")
            elif key=="qm100t_await_auto_return":
                if self.approach is None:
                    raise ValueError("QM approach position receipt is missing")
                await self.settled(stamp,target=self.approach)
                self.motion_pending = False
            elif key=="qm100t_return_2":
                position=await self.settled(stamp, stable_s=3, timeout_s=600)
                # The recorded QM encoder decreases on upward return (642.40
                # at preset 3, 531.37 while returning to preset 2).
                if self.approach is not None and position >= self.approach-.1:
                    if await self.repeat_return_once(agent, ctx, req):
                        position = (await self.read())["values"]["disp2"]
                if self.approach is None or position >= self.approach-.1:
                    raise ValueError("QM preset 2 did not reach the higher position")
                self.returned_position = position
                self.motion_pending = False
            elif key=="qm100t_collect_raw":
                if self.started is None:
                    raise ValueError("QM start receipt is missing")
                self.csv=await agent._call_tool(ctx,"equipment.pyautogui.collect_qm_raw_csv",{
                    "runtime_mode":"live","run_id":self.state.run_id,
                    "equipment_profile_id":self.profile_id,"bridge_id":request["_qm_worker"],
                    "specimen_id":self.state.current_experiment_spec["specimen_id"],
                    "test_type":"Compression","test_no":self.values["test_no"],"sample_no":self.values["sample_no"],
                    "not_before_unix":self.started},state=self.state)
                if not self.csv.get("ok"):
                    raise ValueError(self.csv.get("message") or "QM original CSV is unavailable")
                qm_collection_resume.check_trace(self)
                result.data["equipment_result"]=self.csv
            elif key=="qm100t_next_specimen":
                if self.csv is None:
                    raise ValueError("QM CSV handoff is missing")
            self.__dict__.setdefault("completed", []).append(key)
            if key == "qm100t_next_specimen":
                result.data.update(self.terminal_handoff())
            self.store.transition(record["execution_id"],"VERIFYING")
            self.store.transition(record["execution_id"],"COMPLETED",completion={"status":"skill_step_complete",
                "experiment_id":self.state.experiment_id, "test_no":self.values["test_no"],
                "sample_no":self.values["sample_no"],
                **({"zero_verification": zero_verification} if zero_verification else {})})
            return result
        except Exception as error:
            # Keep the consumed retry receipt even if this attempt also fails.
            recovery = deepcopy(record.get("recovery") or {})
            if isinstance(error, QMInterlock):
                recovery["interlock"] = {"failure_code": error.code, "message": str(error),
                                         "evidence": error.evidence, "automatic_retry": False}
            if self.motion_pending:
                # No load is not proof that the specimen is absent: it may be
                # displaced, held by the robot, or damaged. Further motion is
                # limited to the configured unloaded-return branch below.
                recovery["specimen_confirmation"] = {
                    "status": "awaiting_specimen_confirmation", "state": "unknown",
                    "test_no": self.values.get("test_no"),
                    "sample_no": self.values.get("sample_no"),
                    "test_number_policy": "deferred",
                    "available_test_number_policies": ["keep", "new"],
                    "automatic_motion_allowed": False, "automatic_retry_allowed": False,
                    "required_checks": ["specimen_location", "specimen_condition", "motion_path_clear"],
                }
                try:
                    stopped = await agent._run_equipment_skill(self.state, ctx, {
                        **request, "skill_id": "qm100t_stop",
                        "version": stop_version_for_step(key),
                        "target_profile": self.profile_id, "completion_scope": "skill_step",
                        "sequence_id": f"{self.state.run_id}-qm-stop-after-{key}",
                        "task": "Stop QM100T after an interrupted motion check", "auto_recover": False,
                        "_cancel_requested": None})
                    recovery["automatic_stop"] = {"command_ok": stopped.success, "summary": stopped.summary}
                    if stopped.success:
                        await self.settled(time.time(), stable_s=3, timeout_s=10)
                        recovery["automatic_stop"]["position_stable"] = True
                except Exception as stop_error:
                    recovery.setdefault("automatic_stop", {"command_ok": False})
                    recovery["automatic_stop"].update(position_stable=False, verification_error=str(stop_error))
            # Drain the already-dispatched read-only observation after STOP;
            # cancelling its local task cannot cancel the Windows HTTP action.
            if getattr(self, "pending_skill", None) is not None:
                try:
                    await self.pending_skill
                except Exception:
                    pass
                self.pending_skill = None
            if (isinstance(error, QMInterlock) and error.code == "QM_SPECIMEN_NO_CONTACT"
                    and recovery.get("automatic_stop", {}).get("position_stable") is True):
                try:
                    self.current()
                    reading = await self.read()
                    if reading["units"].get("load") != "kgf" or abs(reading["values"]["load"]) > .1:
                        raise ValueError("정지 후 무부하 상태를 확인할 수 없습니다.")
                    self.no_contact_exit = True
                    self.motion_pending = False
                    recovery["no_contact_return_allowed"] = True
                except ValueError as reason:
                    recovery["no_contact_return_allowed"] = False
                    recovery["return_hold_reason"] = str(reason)
            if isinstance(error, QMInterlock):
                error.recovery = recovery
            self.store.transition(record["execution_id"],"EFFECT_UNKNOWN", recovery=recovery)
            raise

    async def fresh(self, after):
        for _ in range(20):
            self.current()
            if (await self.read())["received_at"]>after:
                return
            await asyncio.sleep(.05)
        raise ValueError("QM post-command Windows readback timed out")

    def check_range(self, m):
        if m["units"].get("load_range")!="kgf" or m["values"].get("load_range")!=int(self.values["load_range_kgf"]):
            raise ValueError("QM load range differs from the confirmed trial")
