"""Compile archive-only specialist profiles from installed module identities."""

from __future__ import annotations

import json
from dataclasses import dataclass

from agents.core.guardian.module import CORE_MODULE as guardian
from agents.core.knowledge.module import CORE_MODULE as knowledge
from agents.module_discovery import discover_agent_modules
from mcp_tools.recorded_review import TOOLS, ReviewTool

PREFIX = "mcp__archive__"
ROOT = """You coordinate an AX4LAB recorded cycle review. Use agent to delegate the operator's
question to the appropriate specialists. Use manipulation for transfers, attempts and clearance.
Use analysis for mass and peak forces. Consult both for a combined review, once each.
Use other specialists only when the question specifically asks for their subject. Let each read its own evidence. Answer concisely in the operator's
language using returned facts and units. Never invent causes or interpret attempts as failures.
Distinguish evaluation-window from full-curve peak. Report missing evidence explicitly.
Never issue commands or describe a new physical action. No internal tool names in the answer."""


@dataclass(frozen=True)
class Profile:
    tool: ReviewTool
    version: str

    @property
    def prompt(self):
        return (
            f"You are the AX4LAB {self.tool.owner} archive specialist. "
            f"Call {PREFIX}{self.tool.name} once, then return ALL fields with their original names and exact units, including any measurements. "
            "No guesses. Missing evidence means unknown. Never operate equipment."
        )

    def definition(self):
        return (
            "---\nname: "
            + self.tool.owner
            + "\ndescription: "
            + json.dumps(self.tool.description)
            + "\nbackground: false\ntools: "
            + json.dumps([PREFIX + self.tool.name])
            + "\n---\n"
            + self.prompt
            + "\n"
        )


def compile_profiles(modules=None):
    installed = {
        m.module_id: m
        for m in ((*discover_agent_modules(), guardian, knowledge) if modules is None else modules)
    }
    return {t.owner: Profile(t, installed[t.owner].version) for t in TOOLS if t.owner in installed}


def project_request(body, profiles):
    """Minimize context and the advertised schema. MCP is independently archive-only."""
    system = body["messages"][0]["content"]
    if not isinstance(system, str):
        raise TypeError("Missing assignment.")
    if system.startswith(ROOT):
        owner = "orchestrator"
        name = "agent"
    else:
        owner = next((k for k, v in profiles.items() if system.startswith(v.prompt)), None)
        if not owner:
            raise ValueError("Unknown assignment.")
        name = PREFIX + profiles[owner].tool.name
    messages = []
    for msg in body["messages"]:
        content = msg.get("content")
        if isinstance(content, list):
            content = "\n".join(
                p.get("text", "")
                for p in content
                if p.get("type") == "text" and not p.get("text", "").startswith("<system-reminder>")
            )
        messages.append({**msg, "content": content})
    messages[0]["content"] = ROOT if name == "agent" else profiles[owner].prompt
    tools = [t for t in body.get("tools", []) if t["function"]["name"] == name]
    if tools and name == "agent":
        tools = [
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": "Delegate a question to one installed specialist. "
                    + " ".join(key + " - " + p.tool.description for key, p in profiles.items()),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "subagent_type": {"type": "string", "enum": list(profiles)},
                            "description": {"type": "string"},
                            "prompt": {"type": "string"},
                        },
                        "required": ["subagent_type", "description", "prompt"],
                        "additionalProperties": False,
                    },
                },
            }
        ]
    if not tools:
        raise ValueError("Assignment tools unavailable.")
    return owner, messages, tools
