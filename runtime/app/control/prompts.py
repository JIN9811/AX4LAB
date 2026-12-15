"""Compose planner prompts and record model usage."""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path
from typing import Any
from app import session_context_window
from orchestrator.state import Stage
from utils.runtime_paths import current_paths
from utils.gyroid_contract import POLICY as GYROID_RESEARCH_POLICY


class PlanningPrompts:
    async def _build_live_orchestrator_prompt(
        self,
        *,
        operator_message: str,
        goal: str,
        constraints: dict[str, Any],
    ) -> str:
        """Build the Live GUI prompt from existing project/runtime guideline context."""
        conversation_memory = self._planning_memory_context(limit=4, max_chars=500)
        state_context = self._planning_state_context()
        return (
            "Live GUI operator conversation for the existing autonomous_researcher runtime.\n"
            "Use this compact project contract as the authoritative instruction basis.\n"
            f"{GYROID_RESEARCH_POLICY}\n"
            f"{self._live_runtime_contract_context()}\n"
            "Use the conversation_memory as short-lived session memory; do not assume it persists after this Live GUI session.\n"
            "Do not create new top-level stages. Use the controller intent state machine before keyword fallback.\n"
            "Intent classes are ask_question, revise_goal, set_constraint, approve_plan, start_dry_run, start_live_run, pause, resume, stop, request_status, select_option, operator_note.\n"
            "Treat `실험 수행` as start_live_run only when required design values are complete; otherwise ask for missing values.\n"
            "Do not add runtime-safety disclaimers. Focus on mission contract, missing values, and the next handoff.\n"
            "Do not use LaTeX math notation. Use plain text arrows like '->' for routes.\n"
            "For normal Live GUI execution, `실험 수행` means generate the design and proceed to the selected printer bridge through Specimen Making Agent. The default selected printer bridge is Bambu Lab X2D.\n"
            "For `테스트 모드`, keep hardware virtual unless Specimen Making Agent receives a printer path. `설치 프린터` means build an ejection-only project_file from the actual sliced artifact and run the selected physical printer upload/start path; `실제 출력` means full physical print.\n"
            "Use validated active-printer defaults unless the operator overrides them. Bambu Lab X2D uses guarded HTTP artifact/SPC Readiness/start gates.\n"
            "Ask for experimental objective, material, specimen size, structure/domain, and any printer/slicer override needed before handoff.\n"
            "If the operator includes `실험 수행` and required design inputs are complete, the controller will hand off to DesignAgent and then continue to the Specimen Making Agent.\n"
            "Respond in concise Korean as the OrchestratorAgent. Use at most 6 short bullets or 140 Korean words.\n\n"
            f"conversation_memory=\n{conversation_memory}\n\n"
            f"state_context={state_context}\n"
            f"goal={goal}\n"
            f"constraints={constraints}\n"
            f"operator_message={operator_message}\n"
            "Required response shape:\n"
            "- Ask for missing experiment-design and live-print inputs.\n"
            "- Summarize the proposed route only once, briefly.\n"
            "- Tell the operator that including `실험 수행` starts DesignAgent -> Specimen Making Agent and, in live mode, the selected printer bridge with SPC Readiness/start gates.\n"
        )

    async def _live_guideline_context(self, *, operator_message: str, goal: str) -> str:
        """Retrieve existing docs context for Live GUI orchestration guidance."""
        query = (
            "orchestrator live gui experiment planning existing runtime stages "
            "DesignAgent printer specimen spec Guardian operator approval "
            f"{goal} {operator_message}"
        )
        retrieved = await self._deps.agent_context.rag.retrieve(query, top_k_local=3)
        chunks = retrieved.get("local_chunks", []) if isinstance(retrieved, dict) else []
        lines = []
        for chunk in chunks:
            if not isinstance(chunk, dict):
                continue
            source = str(chunk.get("source", "Project_guide"))
            text = str(chunk.get("text", "")).strip()
            if text:
                lines.append(f"[source={source}]\n{text[:1200]}")

        specimen_guideline = self._load_optional_guideline(
            (self._deps.paths or current_paths()).system_root / "agents" / "specimen_design_existing_runtime_guideline.txt",
            limit=1800,
        )
        if specimen_guideline:
            lines.append(f"[source=docs/agents/specimen_design_existing_runtime_guideline.txt]\n{specimen_guideline}")
        return "\n\n---\n\n".join(lines) if lines else "No guideline context retrieved; follow current runtime state only."

    async def _build_test_mode_orchestrator_prompt(
        self,
        *,
        operator_message: str,
        goal: str,
        constraints: dict[str, Any],
    ) -> str:
        """Build a prompt that asks the orchestrator LLM to choose concrete test-mode values."""
        conversation_memory = self._planning_memory_context(limit=4, max_chars=500)
        state_context = self._planning_state_context()
        return (
            "Live GUI test-mode orchestration request.\n"
            "Use the existing autonomous_researcher runtime contract.\n"
            f"{self._live_runtime_contract_context()}\n"
            "Use conversation_memory as short-lived Live GUI session memory.\n"
            "Choose concrete test experiment values yourself, then prepare the DesignAgent handoff.\n"
            f"{GYROID_RESEARCH_POLICY}\n"
            "The default specimen must be an FDM-printable closed-shell gyroid TPMS, not a visual-only thin TPMS surface.\n"
            "Test-mode printer handling first asks Specimen Making Agent for `가상 브릿지`, `설치 프린터`, or `실제 출력`. `설치 프린터` slices the generated STL, removes the print body from the sliced artifact, and uploads/starts the resulting ejection-only project_file on the selected physical printer. `실제 출력` performs the full physical print.\n"
            "If operator_message already contains one of those choices, set constraints.printer_test_path accordingly so Specimen Making Agent can continue without asking again.\n"
            "Do not add runtime-safety disclaimers; focus on generated values and handoff.\n"
            "Do not use LaTeX math notation. Use plain text arrows like '->' for routes.\n"
            f"Runtime pipeline after DesignAgent handoff: {self._active_graph_stage_route_text(Stage.DESIGN, stop_at=Stage.GUARDIAN)}.\n"
            "Respond in concise Korean and include a fenced JSON block at the end with this schema:\n"
            "```json\n"
            "{\n"
            "  \"goal\": \"short concrete test goal\",\n"
            "  \"constraints\": {\n"
            "    \"material\": \"PLA\",\n"
            "    \"geometry_type\": \"gyroid\",\n"
            "    \"preferred_geometry_type\": \"gyroid\",\n"
            "    \"max_specimen_size_mm\": [30, 30, 30],\n"
            "    \"specimen_size_mm\": [30, 30, 30],\n"
            "    \"objective_type\": \"maximize_energy_absorption_per_mass\",\n"
            "    \"objective_direction\": \"maximize\",\n"
            "    \"cell_size_mm\": 10.0,\n"
            "    \"wall_thickness_mm\": 1.2,\n"
            "    \"cell_size_bounds_mm\": [5.0, 10.0],\n"
            "    \"wall_thickness_bounds_mm\": [0.6, 1.2],\n"
            "    \"tpms_surface\": \"gyroid\",\n"
            "    \"tpms_resolution\": 72,\n"
            "    \"printability_mode\": \"fdm_closed_shell\",\n"
            "    \"fdm_min_wall_thickness_mm\": 0.4,\n"
            "    \"fdm_max_bridge_distance_mm\": 10.0,\n"
            "    \"fdm_max_unsupported_overhang_deg\": 45,\n"
            "    \"fdm_max_gyroid_wall_cell_ratio\": 0.28,\n"
            "    \"expected_mass_g\": 18.0,\n"
            "    \"max_print_time_min\": 120,\n"
            "    \"printer_model\": \"Bambu Lab X2D\",\n"
            "    \"printer_profile\": \"bambulab_x2d_pla_0p4_nozzle\",\n"
            "    \"slicer_profile_hint\": \"0.2mm_quality\",\n"
            "    \"nozzle_diameter_mm\": 0.4,\n"
            "    \"layer_height_mm\": 0.2,\n"
            "    \"first_layer_height_mm\": 0.2,\n"
            "    \"slow_first_layer_enabled\": true,\n"
            "    \"first_layer_speed_mm_s\": 10.0,\n"
            "    \"bed_temperature_c\": 60.0,\n"
            "    \"first_layer_bed_temperature_c\": 60.0,\n"
            "    \"storage\": \"ftps\",\n"
            "    \"print\": {\"storage\": \"ftps\", \"start_immediately\": false, \"overwrite\": true}\n"
            "  }\n"
            "}\n"
            "```\n\n"
            f"conversation_memory=\n{conversation_memory}\n\n"
            f"state_context={state_context}\n"
            f"operator_message={operator_message}\n"
            f"default_constraints={constraints}\n"
        )

    def _live_runtime_contract_context(self) -> str:
        """Compact docs-derived contract for Live GUI prompts."""
        route = self._active_graph_stage_route_text(Stage.DESIGN, stop_at=Stage.GUARDIAN)
        return (
            "Project contract: Orchestrator routes existing graph-configured stages only. "
            f"Active graph stage order is {route}. "
            "Design Agent chooses metamaterial parameters; deterministic geometry tools create STL; "
            "Specimen Making Agent owns printer.prepare and printer/ejection preparation. "
            "Validated live printer path uses the selected printer bridge. Default is Bambu Lab X2D -> Bambu slicer artifact -> Bambu MQTT/FTPS/HTTP artifact readiness -> guarded SPC Readiness/start gates. "
            "Live mode may physically print after `실험 수행`. Test mode stays virtual unless the operator selects a printer path: `설치 프린터` builds and runs the selected-printer ejection-only project_file derived from the actual sliced artifact; `실제 출력` runs the full physical print. "
            "Bambu installed-printer testing sends one ejection-only project_file derived from the sliced artifact. Bambu actual-print autoejection appends the native bambu_gcode_patch tail to the full print artifact. "
            "Do not use LaTeX route notation such as $\\rightarrow$; use '->' only."
        )

    def _planning_state_context(self) -> dict[str, Any]:
        """Return a compact state summary instead of the full controller state JSON."""
        spec = self._state.current_experiment_spec if isinstance(self._state.current_experiment_spec, dict) else {}
        return {
            "run_id": self._state.run_id,
            "mode": self._state.mode.value,
            "stage": self._state.stage.value,
            "loop_count": self._state.loop_count,
            "active_goal": self._state.active_goal,
            "current_specimen_id": spec.get("specimen_id"),
            "current_geometry_type": spec.get("geometry_type"),
        }

    def _planning_memory_context(self, *, limit: int = 10, max_chars: int = 1200, attachment_sources: dict[str, str] | None = None) -> str:
        """Build compact, session-scoped conversation memory for Live GUI prompts."""
        empty = "No prior Live GUI messages in this session."
        count = min(limit, session_context_window.MAX_RECENT_ROWS)
        if count <= 0:
            return empty
        rows = session_context_window.model_rows(self, self._planning_messages[-count:])
        remaining = session_context_window.MAX_RECENT_UTF8_BYTES
        lines = []
        # Keep the most recent turns under the wire budget, then return them in dialogue order.
        for msg in reversed(rows):
            if not isinstance(msg, dict):
                continue
            if msg.get("research_advice_only"):
                if not msg.get("research_advice"):
                    continue
                content = "A read-only research recommendation is available for explicit follow-up."
            elif msg.get("attachment_scope"):
                content = (attachment_sources or {}).get(msg.get("message_id"), "")
            else:
                content = str(msg.get("content", "")).strip()
            if not content:
                continue
            if len(content) > max_chars:
                content = content[:max_chars] + "..."
            role = str(msg.get("role", "unknown")).strip()[:32] or "unknown"
            model = str(msg.get("model", "")).strip()[:140]
            model_part = f" model={model}" if model else ""
            encoded = f"{role}{model_part}: {content}".encode("utf-8")
            if len(encoded) > remaining:
                lines.append(encoded[:remaining].decode("utf-8", errors="ignore"))
                break
            lines.append(encoded.decode("utf-8"))
            remaining -= len(encoded) + 2
            if remaining <= 0:
                break
        return "\n\n".join(reversed(lines)) if lines else empty

    async def _complete_live_planning_prompt(
        self,
        *,
        prompt: str,
    ):
        """Call the existing orchestrator_plan route for the Live GUI orchestrator chat."""
        timeout_s = self._live_gui_timeout_s()
        last_error: Exception | None = None
        for attempt in range(2):
            try:
                response = await self._deps.agent_context.complete(
                    "orchestrator_plan",
                    prompt,
                    timeout_s=timeout_s,
                    priority=20,
                    owner="operator:live-gui-chat",
                )
                suffix = " after retry" if attempt else ""
                return response, f"Live GUI orchestrator_plan call completed{suffix}. model={response.model}"
            except Exception as exc:
                last_error = exc
                if attempt == 0:
                    # MTP/NVFP4 serving can JIT a few kernels on the first real generation
                    # after readiness. Retry internally so transient cold-start failures do
                    # not become a visible chat failure before the next operator action.
                    await asyncio.sleep(2.0)
                    continue
                raise
        if last_error is not None:
            raise last_error
        raise RuntimeError("Live GUI orchestrator_plan call failed without an exception.")

    @staticmethod
    def _extract_token_usage(raw: dict[str, Any]) -> dict[str, int]:
        """Extract token usage from OpenAI/vLLM or Ollama-style responses."""
        if not isinstance(raw, dict):
            return {}

        def as_int(value: Any) -> int:
            try:
                number = int(float(value))
            except (TypeError, ValueError):
                return 0
            return number if number >= 0 else 0

        usage = raw.get("usage") if isinstance(raw.get("usage"), dict) else {}
        prompt_tokens = as_int(
            usage.get("prompt_tokens")
            or usage.get("input_tokens")
            or raw.get("prompt_eval_count")
            or raw.get("prompt_tokens")
            or raw.get("input_tokens")
        )
        completion_tokens = as_int(
            usage.get("completion_tokens")
            or usage.get("output_tokens")
            or raw.get("eval_count")
            or raw.get("completion_tokens")
            or raw.get("output_tokens")
        )
        total_tokens = as_int(
            usage.get("total_tokens")
            or raw.get("total_tokens")
            or (prompt_tokens + completion_tokens if prompt_tokens or completion_tokens else 0)
        )
        result = {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
        }
        return {key: value for key, value in result.items() if value}

    @staticmethod
    def _extract_reasoning(raw: dict[str, Any]) -> str:
        """Extract model reasoning text from OpenAI/vLLM or Ollama-style responses."""
        if not isinstance(raw, dict):
            return ""
        choices = raw.get("choices")
        if isinstance(choices, list) and choices:
            first = choices[0]
            if isinstance(first, dict):
                message = first.get("message")
                if isinstance(message, dict):
                    for key in ("reasoning", "reasoning_content", "thinking"):
                        value = str(message.get(key, "")).strip()
                        if value and value.lower() != "none":
                            return value
                    # Fallback for Gemma-style channel output when parser output is absent.
                    content = str(message.get("content", ""))
                    match = re.search(r"<\|channel\>\s*thought\s*(.*?)<channel\|>", content, flags=re.DOTALL)
                    if match:
                        return match.group(1).strip()
        message = raw.get("message")
        if isinstance(message, dict):
            for key in ("thinking", "reasoning", "reasoning_content"):
                value = str(message.get(key, "")).strip()
                if value:
                    return value
        for key in ("thinking", "reasoning", "reasoning_content"):
            value = str(raw.get(key, "")).strip()
            if value:
                return value
        return ""

    def _live_gui_timeout_s(self, *, route_author_budget_s: float | None = None) -> float:
        """Resolve Live GUI orchestrator route timeout."""
        default_s = 240.0
        explicit = os.getenv("AUTONOMOUS_PLANNING_PRIMARY_TIMEOUT_S")
        configured = float(self._deps.system_config.get("planning_primary_timeout_seconds", default_s)
                           if explicit is None else explicit)
        if route_author_budget_s is not None:
            # A dedicated author replaces only the ordinary default and respects an explicit shorter limit.
            if explicit is None and configured == default_s:
                return route_author_budget_s
            if not configured > 0:
                raise ValueError("The configured planning timeout must be positive.")
            return min(route_author_budget_s, configured)
        return max(30.0, configured)

    @staticmethod
    def _load_optional_guideline(path: Path, *, limit: int) -> str:
        """Read a local guideline snippet when available."""
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8").strip()[:limit]
