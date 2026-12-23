"""Orchestration admission tracks the handoff under review."""
from agents.module_contract import OwnerContract

CONTRACT = OwnerContract(metadata=("orchestrator_pending_handoff", "orchestrator_stage_entry_key"))
