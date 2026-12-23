"""Fixed policy defaults shared by planning and execution."""

from __future__ import annotations

from orchestrator.runtime_defaults import TEST_MODE_LOOP_CYCLES as DEFAULT_TEST_MODE_LOOP_CYCLES


class ControlDefaults:
    """Shared defaults for one controller."""

    TEST_MODE_FIXED_GEOMETRY = "gyroid"
    TEST_MODE_LOOP_CYCLES = DEFAULT_TEST_MODE_LOOP_CYCLES
    TRANSIENT_PRINTER_COMMUNICATION_FAILURE_CODES = {
        "BAMBU_MQTT_REPORT_TIMEOUT",
        "BAMBU_MQTT_REPORT_NOT_FRESH",
    }
    TRANSIENT_PRINTER_COMMUNICATION_STATUSES = {
        "preprint_communication_failed",
        "communication_timeout",
    }
    PRINTER_COMPLETION_TRANSIENT_FAILURE_LIMIT = 30
    CLOSED_LOOP_FREE_SHAPE_KEYS = {
        "candidate_id",
        "specimen_id",
        "cell_size_mm",
        "wall_thickness_mm",
        "relative_density",
        "porosity",
        "anisotropy_ratio",
        "orientation_deg",
        "defect_seed",
        "defect_ratio",
        "tpms_thickness",
        "expected_mass_g",
        "expected_volume_mm3",
        "expected_print_time_min",
        "expected_manufacturability_score",
        "expected_objective_proxy_score",
        "generation_strategy",
        "generation_reason",
        "validation_warnings",
        "candidate_pool_summary",
        "prior_results_summary",
        "failure_memory_summary",
        "model_note",
    }
