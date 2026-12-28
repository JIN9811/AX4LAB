"""Parse design constraints, execution options and test-mode defaults."""

from __future__ import annotations

import json
import math
import re
from datetime import datetime, timezone
from typing import Any
from copy import deepcopy
from agents.bo.agent import BOAgent
from app import session_context_window
from mcp_tools.tpms_geometry import normalize_geometry_type as normalize_tpms_geometry_type
from orchestrator.state import Mode
from orchestrator.supervisor import normalize_operator_intent
from device_bridges.bambu_bridge import PrinterDeviceBridgeManager
from utils.config_loader import load_all_configs
from utils.runtime_paths import RuntimePaths, current_paths
from utils.printer_profile import adapt_print_profile_for_provider, load_print_profile
from app.control.contracts import PLANNING_TRANSCRIPT_MAX_PAGE_LIMIT
from app.control.defaults import ControlDefaults


class _ProfileSizeDefault(list):
    """Readiness-only display value; serialized or caller-provided sizes are always pins."""


class DesignInputs:
    def _should_trigger_design(self, message: str) -> bool:
        """Detect operator intent to move from orchestration discussion into design generation."""
        intent = normalize_operator_intent(message)
        return bool(intent.get("requires_design_handoff") and intent.get("intent") == "start_live_run")

    @staticmethod
    def _is_generic_planning_goal(value: Any) -> bool:
        """Return whether a goal is a GUI/bootstrap placeholder rather than operator input."""
        text = str(value or "").strip().lower()
        if not text:
            return True
        generic_fragments = (
            "build autonomous",
            "terminal live gui session",
            "design and validate a live-mode specimen plan",
            "autonomous ai researcher",
        )
        return any(fragment in text for fragment in generic_fragments)

    @staticmethod
    def _clean_design_constraints(constraints: dict[str, Any]) -> dict[str, Any]:
        """Keep only concrete experiment-design values, not GUI transport metadata."""
        ignored = {"runtime_contract", "require_operator_approval"}
        cleaned: dict[str, Any] = {}
        for key, value in (constraints or {}).items():
            if key in ignored or value in (None, "", []):
                continue
            cleaned[key] = value
        return cleaned

    @staticmethod
    def _coerce_size_vector(value: Any) -> list[float] | None:
        """Normalize a 3D size vector when present."""
        if isinstance(value, (list, tuple)) and len(value) == 3:
            try:
                parsed = [float(item) for item in value]
            except (TypeError, ValueError):
                return None
            if all(item > 0 for item in parsed):
                return parsed
        return None

    @staticmethod
    def _extract_size_from_text(text: str) -> list[float] | None:
        """Extract dimensions like 30 x 30 x 30 mm from operator text."""
        pattern = (
            r"(\d+(?:\.\d+)?)\s*(?:mm|밀리|미리)?\s*"
            r"(?:x|×|\*)\s*"
            r"(\d+(?:\.\d+)?)\s*(?:mm|밀리|미리)?\s*"
            r"(?:x|×|\*)\s*"
            r"(\d+(?:\.\d+)?)\s*(?:mm|밀리|미리)?"
        )
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if not match:
            return None
        return [float(match.group(idx)) for idx in range(1, 4)]

    @staticmethod
    def _extract_material_from_text(text: str) -> str:
        """Extract common 3DP material names from operator text."""
        upper = text.upper()
        for material in ("PLA", "PETG", "TPU", "ABS", "ASA", "PA", "NYLON", "RESIN"):
            if re.search(rf"(?<![A-Z0-9]){re.escape(material)}(?![A-Z0-9])", upper):
                return "Nylon" if material in {"PA", "NYLON"} else material
        if "나일론" in text:
            return "Nylon"
        if "레진" in text:
            return "resin"
        return ""

    @classmethod
    def _extract_geometry_or_domain_from_text(cls, text: str) -> dict[str, str]:
        """Extract supported geometry or broader lattice domain hints."""
        lowered = text.lower()
        normalized = lowered.replace("-", "_").replace(" ", "_")
        result: dict[str, str] = {}
        from workspaces.design.catalog import DesignCatalog
        matches = [record["id"] for record in DesignCatalog().geometries.values()
                   if re.search(r"(?<![a-z0-9])" + re.escape(record["id"]) + r"(?![a-z0-9])", normalized)]
        if matches:
            geometry = max(matches, key=len)
            return {"geometry_type": geometry, "preferred_geometry_type": geometry, "experiment_domain": geometry}
        geometry_keywords = {
            "gyroid": (
                "gyroid",
                "tpms",
                "tpms_gyroid",
                "gyroid_tpms",
                "metamaterial",
                "bending_dominated",
                "bending-dominated",
                "자이로이드",
                "메타물질",
                "굽힘",
                "벤딩",
            ),
            "auxetic_reentrant": ("auxetic", "reentrant", "re_entrant", "re-entrant", "오제틱"),
            "lattice_octet": ("octet", "옥텟"),
            "lattice_bcc": ("bcc", "body_centered", "body-centered"),
            "lattice_fcc": ("fcc",),
            "honeycomb": ("honeycomb", "허니컴"),
            "random_voronoi": ("voronoi", "보로노이"),
        }
        for geometry, keywords in geometry_keywords.items():
            if any(keyword in lowered or keyword in normalized for keyword in keywords):
                result["geometry_type"] = geometry
                result["preferred_geometry_type"] = geometry
                break
        if "bending" in lowered or "굽힘" in text or "벤딩" in text:
            result["experiment_domain"] = "bending_dominated_lattice"
        elif "lattice" in lowered or "격자" in text:
            result["experiment_domain"] = "lattice"
        elif result.get("geometry_type"):
            result["experiment_domain"] = result["geometry_type"]
        return result

    @staticmethod
    def _extract_objective_from_text(text: str) -> tuple[str, str]:
        """Extract objective type/direction from compact operator text."""
        lowered = text.lower()
        objective = ""
        direction = "maximize"
        from utils.research_objective import uses_sea
        if uses_sea({}, text):
            objective = "maximize_energy_absorption_per_mass"
        elif any(token in lowered for token in ("energy absorption", "에너지 흡수", "흡수량")):
            objective = "energy_density_50pct"
        elif any(token in lowered for token in ("stiffness", "강성")):
            objective = "stiffness"
        elif any(token in lowered for token in ("mass", "질량", "무게")):
            objective = "mass"
        elif any(token in lowered for token in ("strength", "강도")):
            objective = "strength"
        if any(token in lowered for token in ("minimize", "minimum", "최소화", "줄이")):
            direction = "minimize"
        if any(token in lowered for token in ("maximize", "maximum", "최대화", "높이", "늘리")):
            direction = "maximize"
        return objective, direction

    def _extract_design_values_from_text(self, text: str) -> dict[str, Any]:
        """Extract concrete design values from one operator message."""
        values: dict[str, Any] = {}
        # This legacy path consumes the operator transcript. Keep the requested
        # model separate from the current installation's profile and routing.
        if (re.search(r"(?<![a-z0-9_-])(?:bambu\s*lab\s*)?x2d(?![a-z0-9_-])", text, re.I)
                and not re.search(r"말고|제외|하지\s*마|\b(?:not|without|instead of)\b|[?？]", text, re.I)):
            values["printer_model"] = "Bambu Lab X2D"
        size = self._extract_size_from_text(text)
        if size:
            values["specimen_size_mm"] = size
            values["max_specimen_size_mm"] = size
        material = self._extract_material_from_text(text)
        if material:
            values["material"] = material
        values.update(self._extract_geometry_or_domain_from_text(text))
        objective, direction = self._extract_objective_from_text(text)
        if objective:
            values["objective_type"] = objective
            values["objective_direction"] = direction
        nozzle = re.search(r"(?:nozzle|노즐)\s*[:=]?\s*(\d+(?:\.\d+)?)\s*mm", text, flags=re.IGNORECASE)
        if nozzle:
            values["nozzle_diameter_mm"] = float(nozzle.group(1))
        layer = re.search(r"(?:layer|레이어)\s*[:=]?\s*(\d+(?:\.\d+)?)\s*mm", text, flags=re.IGNORECASE)
        if layer:
            values["layer_height_mm"] = float(layer.group(1))
        first_layer_height = re.search(
            r"(?:first\s*layer\s*height|첫\s*레이어\s*높이|초층\s*높이)\s*[:=]?\s*(\d+(?:\.\d+)?)\s*mm",
            text,
            flags=re.IGNORECASE,
        )
        if first_layer_height:
            values["first_layer_height_mm"] = float(first_layer_height.group(1))
        first_layer_speed = re.search(
            r"(?:first\s*layer\s*speed|첫\s*레이어\s*속도|초층\s*속도)\s*[:=]?\s*(\d+(?:\.\d+)?)\s*(?:mm/s|mm\/s)?",
            text,
            flags=re.IGNORECASE,
        )
        if first_layer_speed:
            values["first_layer_speed_mm_s"] = float(first_layer_speed.group(1))
        bed_temp = re.search(
            r"(?:bed\s*(?:temperature|temp)|베드\s*온도)\s*[:=]?\s*(\d+(?:\.\d+)?)\s*(?:c|°c|도)?",
            text,
            flags=re.IGNORECASE,
        )
        if bed_temp:
            values["bed_temperature_c"] = float(bed_temp.group(1))
        first_layer_bed_temp = re.search(
            r"(?:first\s*layer\s*bed\s*(?:temperature|temp)|첫\s*레이어\s*베드\s*온도|초층\s*베드\s*온도)\s*[:=]?\s*(\d+(?:\.\d+)?)\s*(?:c|°c|도)?",
            text,
            flags=re.IGNORECASE,
        )
        if first_layer_bed_temp:
            values["first_layer_bed_temperature_c"] = float(first_layer_bed_temp.group(1))
        max_time = re.search(r"(?:max(?:imum)?\s*print\s*time|최대\s*출력\s*시간|출력\s*시간\s*(?:상한|제한))\s*[:=]?\s*(\d+(?:\.\d+)?)\s*(?:min|분)?", text, flags=re.IGNORECASE)
        if max_time:
            values["max_print_time_min"] = float(max_time.group(1))
        if any(token in text.lower() for token in ("usb", "유에스비")):
            values["storage"] = "usb"
        lowered = text.lower()
        compact = re.sub(r"\s+", "", lowered)
        if any(token in compact for token in ("스커트켜", "skirton", "brimon", "rafton")):
            values["skirt_enabled"] = True
        if any(token in compact for token in ("스커트꺼", "스커트없이", "skirtoff", "brimoff", "raftoff", "noskirt")):
            values["skirt_enabled"] = False
        explicit_top_cap = False
        explicit_bottom_cap = False
        if any(token in compact for token in ("상단캡켜", "상부캡켜", "topcapon", "topcapson")):
            values["top_cap_enabled"] = True
            explicit_top_cap = True
        if any(token in compact for token in ("상단캡꺼", "상단캡없이", "상부캡꺼", "topcapoff", "notopcap")):
            values["top_cap_enabled"] = False
            explicit_top_cap = True
        if any(token in compact for token in ("하단캡켜", "하부캡켜", "bottomcapon", "bottomcapson")):
            values["bottom_cap_enabled"] = True
            explicit_bottom_cap = True
        if any(token in compact for token in ("하단캡꺼", "하단캡없이", "하부캡꺼", "bottomcapoff", "nobottomcap")):
            values["bottom_cap_enabled"] = False
            explicit_bottom_cap = True
        if any(token in compact for token in ("평판켜", "캡켜", "flatcapon", "capson")) and not (explicit_top_cap or explicit_bottom_cap):
            values["top_cap_enabled"] = False
            values["bottom_cap_enabled"] = True
            values["top_bottom_cap"] = True
            values["require_flat_compression_faces"] = False
            if "skin_thickness_mm" not in values:
                values["skin_thickness_mm"] = 0.8
        if explicit_top_cap or explicit_bottom_cap:
            top_cap = bool(values.get("top_cap_enabled", False))
            bottom_cap = bool(values.get("bottom_cap_enabled", True))
            values["top_bottom_cap"] = bool(top_cap or bottom_cap)
            values["require_flat_compression_faces"] = bool(top_cap and bottom_cap)
            if values["top_bottom_cap"] and "skin_thickness_mm" not in values:
                values["skin_thickness_mm"] = 0.8
        if any(token in compact for token in ("평판꺼", "평판없이", "캡꺼", "캡없이", "flatcapoff", "nocap")) and not (
            explicit_top_cap or explicit_bottom_cap
        ):
            values["top_cap_enabled"] = False
            values["bottom_cap_enabled"] = False
            values["top_bottom_cap"] = False
            values["require_flat_compression_faces"] = False
            values["skin_thickness_mm"] = 0.0
        if any(token in text for token in ("실제 출력", "실제 프린트", "출력까지", "프린트까지")):
            values["physical_print_intent"] = True
        return values

    @staticmethod
    def _validated_printer_defaults(*, paths: RuntimePaths | None = None, profile_id: str | None = None) -> dict[str, Any]:
        """Return operator settings for the chosen profile without changing fleet policy."""
        binding = paths or current_paths()
        profile = (
            load_print_profile(path=binding.memory_root / "printer_profile.json")
            if paths is not None else load_print_profile()
        )
        try:
            manager = PrinterDeviceBridgeManager.from_devices_config(load_all_configs(binding.runtime_root / "configs", paths=binding), repo_root=binding.repository_root, paths=binding)
            from device_bridges.printer_fleet.dispatch import snapshot
            policy = snapshot(manager)
            if profile_id:
                if profile_id not in policy["allowed_profile_ids"]:
                    raise ValueError("Printer is outside the selected fleet")
                selected_profile = manager.config.profile(profile_id)
                root = manager.profile_root(selected_profile)
            else:
                selected_profile, _reason = manager.fleet_selection()
                root = manager.profile_root()
            profile = adapt_print_profile_for_provider(
                load_print_profile(root / "printer_profile.json"), selected_profile.provider)
            profile["printer_selection"] = policy
            if profile_id:
                profile["printer_profile_id"] = profile_id
        except Exception:
            if profile_id:
                raise
            # Permit editing an unbound draft when optional fleet settings are unavailable.
        allowed = (
            "printer_selection",
            "printer_profile_id",
            "material",
            "specimen_placement",
            "printer_model",
            "printer_profile",
            "slicer_profile_hint",
            "nozzle_diameter_mm",
            "layer_height_mm",
            "first_layer_height_mm",
            "slow_first_layer_enabled",
            "first_layer_speed_mm_s",
            "bed_temperature_c",
            "first_layer_bed_temperature_c",
            "storage",
            "overwrite",
            "start_immediately_live",
            "allow_ejection",
            "skirt_enabled",
            "bed_leveling_enabled",
            "flow_calibration_enabled",
            "top_cap_enabled",
            "bottom_cap_enabled",
            "top_bottom_cap",
            "skin_thickness_mm",
            "require_flat_compression_faces",
            "test_specimen_size_mm",
            "test_unit_cell_size_mm",
        )
        return {key: profile[key] for key in allowed if key in profile}

    @staticmethod
    def _print_start_calibration_flags(
        defaults: dict[str, Any] | None = None, *, paths: RuntimePaths | None = None
    ) -> dict[str, bool]:
        """Bambu project_file start flags from the operator 3DP profile (default on)."""
        source = defaults if isinstance(defaults, dict) else (
            DesignInputs._validated_printer_defaults(paths=paths)
            if paths is not None else DesignInputs._validated_printer_defaults()
        )
        return {
            "bed_leveling": bool(source.get("bed_leveling_enabled", True)),
            "flow_cali": bool(source.get("flow_calibration_enabled", True)),
        }

    def _with_validated_printer_defaults(self, constraints: dict[str, Any]) -> dict[str, Any]:
        """Apply validated printer defaults while preserving operator overrides."""
        from app import planning_printer
        merged = dict(planning_printer.defaults(self, constraints))
        from workspaces.design.agent_inputs import is_catalog_input
        if "specimen_series" in constraints or is_catalog_input(constraints):
            for key in ("top_cap_enabled", "bottom_cap_enabled", "top_bottom_cap", "skin_thickness_mm",
                        "require_flat_compression_faces", "test_specimen_size_mm", "test_unit_cell_size_mm"):
                merged.pop(key, None)
        merged.update({key: value for key, value in constraints.items() if value not in (None, "", [])})
        return merged

    def _planning_design_history(self):
        history_page = self.planning_messages_page(limit=PLANNING_TRANSCRIPT_MAX_PAGE_LIMIT)
        history_entries = list(history_page.get("messages", []))
        seen_history_keys = {
            str(entry.get("message_id") or entry.get("transcript_index") or id(entry))
            for entry in history_entries
            if isinstance(entry, dict)
        }
        for entry in self._planning_messages[-PLANNING_TRANSCRIPT_MAX_PAGE_LIMIT:]:
            if not isinstance(entry, dict) or entry.get("attachment_scope"):
                continue
            key = str(entry.get("message_id") or entry.get("transcript_index") or id(entry))
            if key in seen_history_keys:
                continue
            history_entries.append(entry)
            seen_history_keys.add(key)
        return session_context_window.reusable_rows(self, history_entries)

    def _reviewed_run_inputs(self, constraints, workcell=None, *, direct=False):
        """Bind newly admitted inputs before dependent review, never during a previous series."""
        from agents.design.agent import DesignAgent
        from agents.manipulation.saved_task import binding
        from agents.specimen.agent import SpecimenMakingAgent
        from orchestrator.settings_setup import run_target
        state = self._state
        workcell = workcell or {}
        from app import planning_printer, planning_schedule, planning_trial
        choice = planning_printer.requested(self, constraints)
        if (choice.get("profile_id") or choice.get("profiles")) and state.mode == Mode.LIVE and not self._is_planning_test_spec(constraints):
            reviewed = workcell.get("schedule") or {}
            planning_printer.match(choice, reviewed.get("routes") or [])
            width = 2 if choice.get("profiles") else 1
            if reviewed.get("width") != width or workcell.get("mtc_task") != reviewed["routes"][0].get("task"):
                raise ValueError("Check the transfer task for the printer reviewed in Chat.")
        proposed = planning_trial.requested(constraints)
        if proposed and state.mode == Mode.LIVE and not self._is_planning_test_spec(constraints):
            trial = workcell.get("qm100t_trial") or {}
            if trial.get("confirmed") is not True:
                raise ValueError("Review the proposed QM100T trial in the workcell.")
            planning_trial.match(proposed, trial.get("parameters") or {})
        expected = planning_schedule.requested(constraints)
        if expected and (self._is_planning_test_spec(constraints) or state.mode == Mode.TEST):
            # A confirmed Test Mode setting has priority over the preset. Do
            # not replace a reviewed Chat schedule if that setting conflicts.
            count = self._requested_cycle_limit(constraints)
            from app.virtual_series import parallel_virtual
            if parallel_virtual(constraints, state):
                planning_schedule.match(expected, count, 2)
            else:
                try:
                    planning_schedule.match(expected, count, 1)
                except ValueError as exc:
                    raise ValueError(f"Review the schedule in Chat. Test Mode uses {count} cycles and one printer.") from exc
        elif expected and state.mode == Mode.LIVE:
            reviewed = workcell.get("schedule") or {}
            planning_schedule.match(expected, reviewed.get("limit"), reviewed.get("width"))
        if "specimen_series" in constraints:
            from workspaces.design.series import pin
            constraints = pin(constraints, self._paths.memory_root)
            plan = workcell.get("schedule") or {}
            if run_target(state, "design.profile") or workcell.get("existing_specimen"):
                raise ValueError("Select the catalog series without a separate single-profile or existing specimen.")
            if state.mode == Mode.LIVE and (
                    plan.get("specimen_series_sha256") != constraints["specimen_series_sha256"]
                    or plan.get("limit") != len(constraints["specimen_series"])
                    or workcell.get("size") != constraints["specimen_size_mm"]):
                raise ValueError("Review the same catalog series, dimensions and count before starting.")
        if constraints.get("existing_specimen") is True or workcell.get("existing_specimen"):
            if (direct or state.mode != Mode.LIVE or constraints.get("existing_specimen") is not True
                    or workcell.get("existing_specimen") is not True or run_target(state, "design.profile")
                    or run_target(state, "test_mode")):
                raise ValueError("A supplied specimen requires a reviewed Live workcell without design or test overrides")
        if run_target(state, "test_mode"):
            if not self._is_planning_test_cycle(constraints) and state.mode != Mode.TEST:
                raise ValueError("The reviewed cycle count requires a test run")
            constraints["test_total_cycles"] = self._planning_cycle_limit(constraints)
            if direct:
                self._bind_planning_cycle_contract(constraints)
        if run_target(state, "design.profile"):
            derived = [key for key in ("specimen_size_mm", "max_specimen_size_mm")
                       if isinstance(constraints.get(key), _ProfileSizeDefault)]
            constraints = {key: value for key, value in constraints.items() if key not in derived}
            constraints = DesignAgent.reviewed_inputs(state, constraints, self._paths.memory_root)
            if "max_specimen_size_mm" in derived:
                constraints["max_specimen_size_mm"] = list(constraints["specimen_size_mm"])
            if workcell.get("size") and constraints["specimen_size_mm"] != workcell["size"]:
                raise ValueError("Review the workcell for the changed specimen size")
        if run_target(state, "lerobot.manipulation") and (
                binding(constraints) is not None or workcell.get("mtc_task")
                or constraints.get("manipulation_strategy") == "fixed_kinematic"):
            raise ValueError("The reviewed rollout cannot replace a planned task")
        target = run_target(state, "equipment.computer_use")
        if target and any(v and v != target for v in (
                constraints.get("equipment_profile_id"), (workcell.get("experiment_devices") or {}).get("utm"))):
            raise ValueError("The reviewed equipment differs from the planned UTM")
        return SpecimenMakingAgent.reviewed_inputs(state, constraints, workcell=workcell)

    def _planning_start_readiness(self, *, goal, constraints, include_history):
        readiness = self._planning_design_handoff_readiness(goal=goal, constraints=constraints,
                                                            include_history=include_history)
        admitted = readiness["constraints"]
        if (admitted.get("existing_specimen") is not True and self._state.mode == Mode.LIVE
                and not self._is_planning_test_spec(admitted)):
            print_request = dict(admitted.get("print") or {})
            print_request.setdefault("start_immediately", True)
            admitted["print"] = print_request
        return readiness

    def _planning_design_handoff_readiness(self, *, goal: str | None, constraints: dict[str, Any],
                                           include_history: bool = True) -> dict[str, Any]:
        """Collect current Live GUI design inputs and decide whether handoff can proceed."""
        merged_constraints: dict[str, Any] = {}
        detected_goal = "" if self._is_generic_planning_goal(goal) else str(goal or "").strip()

        if "specimen_series" in constraints and (not constraints["specimen_series"]
                or constraints.get("existing_specimen") is True):
            raise ValueError("A catalog series requires an ordered list of designs for fabrication.")

        if constraints.get("existing_specimen") is True:
            # Only this review's goal and dimensions apply to the reference design.
            from utils.research_objective import has_research_goal
            supplied = {"existing_specimen": True}
            from app import planning_printer, planning_trial
            if planning_printer.KEY in constraints:
                supplied[planning_printer.KEY] = planning_printer.requested(self, constraints)
            if planning_trial.KEY in constraints:
                supplied[planning_trial.KEY] = planning_trial.requested(constraints)
            missing = []
            if not has_research_goal(detected_goal):
                missing.append({"field": "실험 목표", "key": "objective", "example": "예: 기존 시편 압축시험"})
            size = constraints.get("specimen_size_mm")
            if (isinstance(size, list) and len(size) == 3
                    and all(type(x) in (int, float) and math.isfinite(x) and x > 0 for x in size)):
                supplied["specimen_size_mm"] = [float(x) for x in size]
            else:
                missing.append({"field": "시편 크기", "key": "specimen_size_mm", "example": "예: 50 x 50 x 50 mm"})
            return {"goal": detected_goal, "constraints": supplied, "missing": missing}

        history_entries = self._planning_design_history() if include_history else ()
        for entry in history_entries:
            if not isinstance(entry, dict) or entry.get("role") != "operator":
                continue
            if entry.get("knowledge_request"):
                continue
            entry_constraints = entry.get("constraints") if isinstance(entry.get("constraints"), dict) else {}
            if entry_constraints.get("existing_specimen") is True:
                continue
            merged_constraints.update(self._clean_design_constraints(entry_constraints))
            if entry.get("conversation_input"):
                continue
            content = str(entry.get("content", ""))
            extracted = self._extract_design_values_from_text(content)
            merged_constraints.update({key: value for key, value in extracted.items() if value not in (None, "", [])})
            if not detected_goal and not self._should_trigger_design(content):
                maybe_objective, _ = self._extract_objective_from_text(content)
                if maybe_objective or any(token in content for token in ("실험", "시편", "압축", "compression")):
                    detected_goal = content.strip()

        # Keep research inputs reusable. Bind device identity, calibration and
        # dispatch options to this review and the selected printer's live profile.
        for key in ("support_removal_verified", "specimen_series", "specimen_series_sha256",
                    "specimen_count", "parallel_printers", "requested_printer", "requested_trial",
                    "printer_profile_id", "printer_selection", "printer_model", "printer_profile",
                    "slicer_profile_hint", "specimen_placement", "print", "storage", "overwrite",
                    "bed_leveling_enabled", "flow_calibration_enabled", "start_immediately_live",
                    "allow_ejection", "first_layer_speed_mm_s", "slow_first_layer_enabled",
                    "first_layer_height_mm", "first_layer_bed_temperature_c", "bed_temperature_c"):
            merged_constraints.pop(key, None)
        merged_constraints.update(self._clean_design_constraints(constraints))
        merged_constraints = self._with_validated_printer_defaults(merged_constraints)
        if not detected_goal and not self._is_generic_planning_goal(self._state.active_goal):
            detected_goal = self._state.active_goal

        from workspaces.design.agent_inputs import resolve_agent_inputs
        if "specimen_series" in merged_constraints:
            from workspaces.design.series import pin
            merged_constraints = pin(merged_constraints, self._paths.memory_root)
            geometry_contract = None
        else:
            geometry_contract = resolve_agent_inputs(merged_constraints, memory_root=self._paths.memory_root)
        profile_size_default = (geometry_contract and geometry_contract.get("design_profile_id")
                                and "specimen_size_mm" not in merged_constraints)
        if geometry_contract is not None:
            request = geometry_contract["geometry_request"]
            merged_constraints.update(geometry_type=request["geometry_id"],
                specimen_size_mm=deepcopy(request["specimen_size_mm"]))

        size = self._coerce_size_vector(
            merged_constraints.get("specimen_size_mm") or merged_constraints.get("max_specimen_size_mm")
        )
        if size:
            if profile_size_default:
                size = _ProfileSizeDefault(size)
            merged_constraints["specimen_size_mm"] = size
            merged_constraints.setdefault("max_specimen_size_mm", size)

        has_goal = bool(detected_goal)
        has_material = bool(str(merged_constraints.get("material", "")).strip())
        has_size = bool(size)
        has_domain = bool(
            merged_constraints.get("specimen_series")
            or str(merged_constraints.get("geometry_type", "")).strip()
            or str(merged_constraints.get("preferred_geometry_type", "")).strip()
            or str(merged_constraints.get("experiment_domain", "")).strip()
        )

        missing: list[dict[str, str]] = []
        if not has_goal:
            missing.append(
                {
                    "field": "실험 목표/평가지표",
                    "key": "objective",
                    "example": "예: 압축 시편의 specific energy absorption을 최대화",
                }
            )
        if not has_material:
            missing.append({"field": "재료", "key": "material", "example": "예: PLA 또는 PETG"})
        if not has_size:
            missing.append({"field": "시편 크기", "key": "specimen_size_mm", "example": "예: 30 x 30 x 30 mm"})
        if not has_domain:
            missing.append(
                {
                    "field": "구조/실험 domain",
                    "key": "geometry_or_domain",
                    "example": "예: TPMS gyroid, gyroid metamaterial, BCC lattice",
                }
            )
        if geometry_contract is None and "gyroid" in str(merged_constraints.get("geometry_type") or merged_constraints.get("preferred_geometry_type") or merged_constraints.get("experiment_domain") or "").lower():
            from utils.gyroid_contract import BOUNDS, parameter_space
            for key in BOUNDS:
                if merged_constraints.get(key) is None:
                    missing.append({"field": key, "key": key, "example": "Continuous [lower, upper] range"})
            parameter_space(merged_constraints)
        return {"goal": detected_goal, "constraints": merged_constraints, "missing": missing}

    def _format_design_readiness_message(self, readiness: dict[str, Any]) -> str:
        """Describe current and missing values before DesignAgent handoff."""
        constraints = readiness.get("constraints", {}) if isinstance(readiness.get("constraints"), dict) else {}
        goal = str(readiness.get("goal") or "").strip()

        def value_or_missing(value: Any) -> str:
            if value in (None, "", []):
                return "미입력"
            if isinstance(value, list):
                return json.dumps(value, ensure_ascii=False)
            return str(value)

        current_rows = [
            ("실험 목표/평가지표", goal),
            ("재료", constraints.get("material")),
            ("시편 크기 mm", constraints.get("specimen_size_mm") or constraints.get("max_specimen_size_mm")),
            (
                "구조/domain",
                constraints.get("geometry_type")
                or constraints.get("preferred_geometry_type")
                or constraints.get("experiment_domain"),
            ),
            ("프린터", constraints.get("printer_model")),
            ("노즐/레이어", self._join_optional_values([constraints.get("nozzle_diameter_mm"), constraints.get("layer_height_mm")], " / ")),
            ("첫 레이어 높이", constraints.get("first_layer_height_mm")),
            (
                "첫 레이어 속도 저하",
                f"{constraints.get('first_layer_speed_mm_s')} mm/s" if constraints.get("slow_first_layer_enabled", True) else "미사용",
            ),
            (
                "베드 온도",
                self._join_optional_values(
                    [constraints.get("bed_temperature_c"), constraints.get("first_layer_bed_temperature_c")],
                    " / ",
                ),
            ),
            *([("요청한 최대 출력시간(분)", constraints["max_print_time_min"])] if constraints.get("max_print_time_min") else []),
            ("전송/storage", constraints.get("storage")),
            ("스커트/브림/래프트", "사용" if constraints.get("skirt_enabled") else "미사용"),
            (
                "cap/skin",
                (
                    f"bottom={bool(constraints.get('bottom_cap_enabled'))}, "
                    f"top={bool(constraints.get('top_cap_enabled'))}, "
                    f"skin={constraints.get('skin_thickness_mm', 0.0)} mm"
                )
                if constraints.get("top_bottom_cap")
                else "미사용",
            ),
            ("실제 출력", "live mode에서 실험 수행 시 upload/start"),
        ]
        missing = readiness.get("missing", [])
        missing_lines = [
            f"- {item['field']}: {item['example']}"
            for item in missing
            if isinstance(item, dict) and item.get("field")
        ]
        return (
            "아직 Design Agent로 넘기기엔 필수 실험값이 부족합니다. 임의값으로 진행하지 않고, 아래 값을 먼저 확인하겠습니다.\n\n"
            "현재 확인된 값:\n"
            + "\n".join(f"- {label}: {value_or_missing(value)}" for label, value in current_rows)
            + "\n\n"
            "추가로 필요한 값:\n"
            + "\n".join(missing_lines)
            + "\n\n"
            "한 번에 입력하는 예:\n"
            "\"PLA로 30 x 30 x 30 mm TPMS gyroid 압축 시편을 만들고, "
            "specific energy absorption을 최대화. FDM 출력 가능한 closed-shell 구조로 하고, "
            "프린터는 Bambu Lab X2D, nozzle 0.4 mm, layer 0.2 mm, "
            "실험 수행\""
        )

    @staticmethod
    def _join_optional_values(values: list[Any], sep: str) -> str:
        """Join non-empty values for compact display."""
        clean = [str(value) for value in values if value not in (None, "", [])]
        return sep.join(clean)

    async def _request_missing_design_values(
        self,
        readiness: dict[str, Any],
        *,
        session_id: str | None,
    ) -> dict[str, Any]:
        """Ask the operator for required values instead of fabricating a design."""
        content = self._format_design_readiness_message(readiness)
        await self._append_planning_message(
            {
                "role": "orchestrator",
                "content": content,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "model": "orchestrator_plan",
                "ok": True,
                "requires_design_inputs": True,
                "current_design_inputs": readiness.get("constraints", {}),
                "missing_design_inputs": readiness.get("missing", []),
            },
            event_type="planning_design_inputs_required",
            message="Design handoff blocked until required operator inputs are provided.",
            level="INFO",
        )
        return {
            "ok": True,
            "message": "Design handoff requires operator inputs.",
            "session": self.planning_snapshot(session_id=session_id),
        }

    @staticmethod
    def _should_trigger_test_design(message: str) -> bool:
        """Recognize the standalone shortcut. Scheduled virtual requests are parsed separately."""
        from app.planning_schedule import cleanup_shortcut
        if cleanup_shortcut(message):
            return True
        normalized = re.sub(r"\s+", "", message.lower())
        return re.fullmatch(
            r"(?:테스트모드|test(?:mode)?)"
            r"(?:,?(?:가상(?:브릿지|브리지)?|(?:설치|실제)프린터|실제출력|"
            r"virtual(?:bridge)?|(?:installed|real)printer|(?:physical|actual|start)print))?",
            normalized,
        ) is not None

    def _default_test_constraints(self, constraints: dict[str, Any]) -> dict[str, Any]:
        """Fill missing Live GUI constraints with deterministic test-mode defaults."""
        printer_defaults = self._validated_printer_defaults(paths=self._paths)
        from experiments.device_selection import selection
        selected = selection(self._paths.memory_root)
        test_unit_cell_size_mm = float(printer_defaults.get("test_unit_cell_size_mm", 10.0))
        domain = BOAgent.defaults()["parameter_space"]
        defaults: dict[str, Any] = {
            "material": printer_defaults.get("material", "PLA"),
            "specimen_placement": printer_defaults.get("specimen_placement", {"mode": "auto"}),
            "max_specimen_size_mm": printer_defaults.get("test_specimen_size_mm", [30, 30, 30]),
            "geometry_type": ControlDefaults.TEST_MODE_FIXED_GEOMETRY,
            "preferred_geometry_type": ControlDefaults.TEST_MODE_FIXED_GEOMETRY,
            "specimen_size_mm": printer_defaults.get("test_specimen_size_mm", [30, 30, 30]),
            "objective_type": "maximize_energy_absorption_per_mass",
            "objective_direction": "maximize",
            "infill_pattern": ControlDefaults.TEST_MODE_FIXED_GEOMETRY,
            "infill_density_percent": 35,
            "layer_height_mm": printer_defaults.get("layer_height_mm", 0.2),
            "first_layer_height_mm": printer_defaults.get("first_layer_height_mm", printer_defaults.get("layer_height_mm", 0.2)),
            "slow_first_layer_enabled": printer_defaults.get("slow_first_layer_enabled", True),
            "first_layer_speed_mm_s": printer_defaults.get("first_layer_speed_mm_s", 10.0),
            "bed_temperature_c": printer_defaults.get("bed_temperature_c", 60.0),
            "first_layer_bed_temperature_c": printer_defaults.get("first_layer_bed_temperature_c", 60.0),
            "wall_thickness_mm": 1.2,
            "cell_size_mm": test_unit_cell_size_mm,
            # Density and the physical surface level are derived from wall
            # and period. The BO domain carries the independent-level sentinel.
            "gyroid_parameterization": domain["gyroid_parameterization"][0],
            "cell_size_bounds_mm": list(domain["cell_size_mm"]),
            "wall_thickness_bounds_mm": list(domain["wall_thickness_mm"]),
            "skin_thickness_mm": printer_defaults.get("skin_thickness_mm", 0.8),
            "top_cap_enabled": printer_defaults.get("top_cap_enabled", False),
            "bottom_cap_enabled": printer_defaults.get("bottom_cap_enabled", True),
            "top_bottom_cap": printer_defaults.get("top_bottom_cap", True),
            "skirt_enabled": printer_defaults.get("skirt_enabled", False),
            "tpms_surface": "gyroid",
            "tpms_thickness": domain["tpms_thickness"][0],
            "tpms_resolution": 72,
            "printability_mode": "fdm_closed_shell",
            "require_flat_compression_faces": printer_defaults.get("require_flat_compression_faces", False),
            "fdm_min_wall_thickness_mm": 0.4,
            "fdm_max_bridge_distance_mm": min(test_unit_cell_size_mm, 10.0),
            "fdm_max_unsupported_overhang_deg": 45.0,
            "fdm_max_gyroid_wall_cell_ratio": 0.28,
            "printer_selection": printer_defaults.get("printer_selection"),
            "printer_model": printer_defaults.get("printer_model", "Bambu Lab X2D"),
            "printer_profile": printer_defaults.get("printer_profile", "bambulab_x2d_pla_0p4_nozzle"),
            "equipment_profile_id": selected.get("utm", "utm_windows_v1"),
            "slicer_profile_hint": printer_defaults.get("slicer_profile_hint", "0.2mm_quality"),
            "nozzle_diameter_mm": printer_defaults.get("nozzle_diameter_mm", 0.4),
            "storage": printer_defaults.get("storage", "ftps"),
            "print": {
                "storage": printer_defaults.get("storage", "ftps"),
                "start_immediately": False,
                "overwrite": printer_defaults.get("overwrite", True),
                "physical_intent": False,
                "skirt_enabled": printer_defaults.get("skirt_enabled", False),
            },
            "ejection": {"enabled": bool(printer_defaults.get("allow_ejection", False))},
            "test_mode_autofill": True,
        }
        merged = dict(defaults)
        merged.update({key: value for key, value in constraints.items() if value not in (None, "", [])})
        geometry = DesignInputs._normalize_planning_geometry_type(merged.get("geometry_type")) or ControlDefaults.TEST_MODE_FIXED_GEOMETRY
        merged["geometry_type"] = geometry
        merged["preferred_geometry_type"] = DesignInputs._normalize_planning_geometry_type(
            merged.get("preferred_geometry_type") or geometry
        ) or geometry
        return merged

    @staticmethod
    def _extract_test_mode_payload(text: str) -> dict[str, Any]:
        """Parse the orchestrator's test-mode JSON block when available."""
        matches = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
        candidates = matches or re.findall(r"(\{.*\})", text, flags=re.DOTALL)
        for candidate in candidates:
            try:
                payload = json.loads(candidate)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict):
                return payload
        return {}

    @staticmethod
    def _normalize_test_mode_constraints(defaults: dict[str, Any], llm_constraints: dict[str, Any]) -> dict[str, Any]:
        """Merge LLM-selected test values with safe defaults and normalize equivalent size keys."""
        merged = dict(defaults)
        merged.update({key: value for key, value in llm_constraints.items()
                       if key not in {"support_removal_verified", "boundary_cleanup"} and value not in (None, "", [])})
        if "execution_policy" in defaults or "execution_policy" in llm_constraints:
            default_policy = defaults.get("execution_policy", {})
            requested_policy = llm_constraints.get("execution_policy", {})
            if not isinstance(default_policy, dict) or not isinstance(requested_policy, dict):
                raise ValueError("unsupported execution policy: expected a mapping")
            normalized_policy = DesignInputs._normalize_execution_policy(
                {**default_policy, **requested_policy}
            )
            if normalized_policy:
                merged["execution_policy"] = normalized_policy
            else:
                merged.pop("execution_policy", None)
        else:
            merged.pop("execution_policy", None)
        if "specimen_size_mm" in merged and "max_specimen_size_mm" not in llm_constraints:
            merged["max_specimen_size_mm"] = merged["specimen_size_mm"]
        if "max_specimen_size_mm" in merged and "specimen_size_mm" not in llm_constraints:
            merged["specimen_size_mm"] = merged["max_specimen_size_mm"]
        forced_geometry = ControlDefaults.TEST_MODE_FIXED_GEOMETRY
        merged["geometry_type"] = forced_geometry
        merged["preferred_geometry_type"] = forced_geometry
        merged["infill_pattern"] = forced_geometry
        merged["tpms_surface"] = "gyroid"
        merged["cell_size_mm"] = float(merged.get("cell_size_mm", defaults.get("cell_size_mm", 10.0)))
        merged.setdefault("tpms_thickness", BOAgent.DEFAULT_PARAMETER_SPACE["tpms_thickness"][0])
        merged.setdefault("gyroid_parameterization", BOAgent.DEFAULT_PARAMETER_SPACE["gyroid_parameterization"][0])
        merged["tpms_resolution"] = merged.get("tpms_resolution", 72)
        merged["printability_mode"] = "fdm_closed_shell"
        explicit_top_cap = "top_cap_enabled" in llm_constraints
        explicit_bottom_cap = "bottom_cap_enabled" in llm_constraints
        explicit_legacy_cap = "top_bottom_cap" in llm_constraints
        if explicit_top_cap or explicit_bottom_cap:
            merged["top_cap_enabled"] = bool(merged.get("top_cap_enabled", defaults.get("top_cap_enabled", False)))
            merged["bottom_cap_enabled"] = bool(merged.get("bottom_cap_enabled", defaults.get("bottom_cap_enabled", True)))
        elif explicit_legacy_cap:
            legacy_cap = bool(merged.get("top_bottom_cap", defaults.get("top_bottom_cap", True)))
            merged["top_cap_enabled"] = False
            merged["bottom_cap_enabled"] = legacy_cap
        else:
            merged["top_cap_enabled"] = bool(defaults.get("top_cap_enabled", False))
            merged["bottom_cap_enabled"] = bool(defaults.get("bottom_cap_enabled", True))
        merged["top_bottom_cap"] = bool(merged["top_cap_enabled"] or merged["bottom_cap_enabled"])
        if merged["top_bottom_cap"]:
            merged["skin_thickness_mm"] = max(
                0.2,
                float(merged.get("skin_thickness_mm", defaults.get("skin_thickness_mm", 0.8)) or 0.8),
            )
            merged["require_flat_compression_faces"] = bool(
                merged.get("require_flat_compression_faces", defaults.get("require_flat_compression_faces", False))
                and merged["top_cap_enabled"]
                and merged["bottom_cap_enabled"]
            )
        else:
            merged["skin_thickness_mm"] = 0.0
            merged["require_flat_compression_faces"] = False
        merged["fdm_min_wall_thickness_mm"] = merged.get("fdm_min_wall_thickness_mm", 0.4)
        merged["fdm_max_bridge_distance_mm"] = merged.get("fdm_max_bridge_distance_mm", 10.0)
        merged["fdm_max_unsupported_overhang_deg"] = merged.get("fdm_max_unsupported_overhang_deg", 45.0)
        merged["fdm_max_gyroid_wall_cell_ratio"] = merged.get("fdm_max_gyroid_wall_cell_ratio", 0.28)
        merged["print"] = {
            **{"storage": "usb", "start_immediately": False, "overwrite": True, "physical_intent": False},
            **(merged.get("print") if isinstance(merged.get("print"), dict) else {}),
            "start_immediately": False,
            "physical_intent": False,
            "skirt_enabled": bool(merged.get("skirt_enabled", defaults.get("skirt_enabled", False))),
        }
        default_ejection = defaults.get("ejection") if isinstance(defaults.get("ejection"), dict) else {}
        requested_ejection = merged.get("ejection") if isinstance(merged.get("ejection"), dict) else {}
        merged["ejection"] = {
            **default_ejection,
            **requested_ejection,
            "enabled": bool(requested_ejection.get("enabled", default_ejection.get("enabled", False))),
        }
        requested_optimization = (
            merged.get("design_optimization")
            if isinstance(merged.get("design_optimization"), dict)
            else {}
        )
        requested_initial = (
            requested_optimization.get("initial_design")
            if isinstance(requested_optimization.get("initial_design"), dict)
            else {}
        )
        try:
            initial_design_size = max(
                2,
                int(requested_initial.get("size", BOAgent.defaults()["initial_design_size"])),
            )
        except (TypeError, ValueError):
            initial_design_size = int(BOAgent.defaults()["initial_design_size"])
        try:
            initial_design_seed = int(requested_initial.get("seed", 7))
        except (TypeError, ValueError):
            initial_design_seed = 7
        merged["design_optimization"] = {
            "schema": "design_optimization_contract.v1",
            "objective": {
                "metric": "specific_energy_absorption_J_per_g",
                "direction": "maximize",
                "unit": "J/g",
            },
            "active_variables": {
                "cell_size_mm": {
                    "definition": "spatial period in mm; centered crop preserves decimal pitch",
                    "bounds": merged.get("cell_size_bounds_mm", [5.0, 10.0]),
                },
                "wall_thickness_mm": {
                    "bounds": merged.get("wall_thickness_bounds_mm", [0.6, 1.2]),
                    "normalization": "min_max_0_1",
                },
            },
            "initial_design": {
                "sampler": "latin_hypercube",
                "size": initial_design_size,
                "seed": initial_design_seed,
            },
            "surrogate": {
                "model": "single_task_gp",
                "kernel": "ard_matern_5_2_plus_noise",
            },
            "acquisition": "expected_improvement",
        }
        merged["test_mode_llm_generated"] = True
        return merged

    @staticmethod
    def _normalize_planning_geometry_type(value: Any) -> str:
        """Normalize legacy Live GUI geometry names into supported specimen-design names."""
        text = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
        if text == "gyroid":
            # Both the catalog and the legacy fallback retain this canonical name.
            return text
        from workspaces.design.agent_inputs import canonical_geometry
        from workspaces.design.catalog import DesignCatalog
        catalog_name = canonical_geometry(text)
        if any(record["id"] == catalog_name for record in DesignCatalog().geometries.values()):
            return catalog_name
        aliases = {
            "lattice": "gyroid",
            "tpms": "gyroid",
            "tpms_gyroid": "gyroid",
            "gyroid_tpms": "gyroid",
            "metamaterial": "gyroid",
            "bending_dominated": "gyroid",
            "bending_dominated_lattice": "gyroid",
            "bcc": "lattice_bcc",
            "fcc": "lattice_fcc",
            "octet": "lattice_octet",
            "octet_lattice": "lattice_octet",
            "compression_cube": "gyroid",
            "cube": "gyroid",
        }
        normalized = aliases.get(text, normalize_tpms_geometry_type(text))
        supported = {
            "lattice_bcc",
            "lattice_fcc",
            "lattice_octet",
            "gyroid",
            "honeycomb",
            "auxetic_reentrant",
            "random_voronoi",
        }
        return normalized if normalized in supported else ""

    @staticmethod
    def _normalize_execution_policy(value: Any) -> dict[str, str]:
        """Validate the additive per-stage execution boundary contract."""
        if value in (None, "", {}):
            return {}
        if not isinstance(value, dict):
            raise ValueError("unsupported execution policy: expected a mapping")
        allowed_stages = {"printer", "vision", "manipulation", "lab_equipment", "analysis", "bo"}
        allowed_modes = {"execute", "preflight_only"}
        normalized: dict[str, str] = {
            "printer": "preflight_only",
            "vision": "preflight_only",
            "manipulation": "preflight_only",
            "lab_equipment": "preflight_only",
            "analysis": "execute",
            "bo": "execute",
        }
        for raw_stage, raw_mode in value.items():
            stage = str(raw_stage or "").strip()
            mode = str(raw_mode or "").strip().lower()
            if stage not in allowed_stages or mode not in allowed_modes:
                raise ValueError(f"unsupported execution policy: {stage}={mode}")
            normalized[stage] = mode
        return normalized

    @staticmethod
    def _parse_specimen_printer_choice(message: str) -> str:
        normalized = re.sub(r"\s+", "", message.lower())
        if any(token in normalized for token in ("실제출력", "출력", "actualprint", "physicalprint", "startprint")):
            return "physical_print"
        if any(token in normalized for token in ("가상", "virtual", "bridge", "브릿지", "브리지")):
            return "virtual_bridge"
        if any(token in normalized for token in ("설치", "실제", "프린터", "printer", "real")):
            return "installed_printer"
        return ""

    @staticmethod
    def _is_connection_retry_message(message: str) -> bool:
        normalized = re.sub(r"\s+", "", message.lower())
        if normalized in {"완료", "재시도", "retry", "done"}:
            return True
        retry_tokens = (
            "연결정보입력완료",
            "연결정보저장완료",
            "입력완료",
            "저장완료",
            "설정완료",
            "connectiondone",
            "connectionready",
        )
        return any(token in normalized for token in retry_tokens)
