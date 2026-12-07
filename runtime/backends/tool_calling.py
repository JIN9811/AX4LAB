"""Native Chat Completions boundary: validated transcript in, proposals out."""
from __future__ import annotations

from dataclasses import dataclass
import json
import re


def _object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key in tool arguments")
    return obj


def _nonfinite(value):
    raise ValueError("nonfinite number in native tool JSON")


class NativeResponseRejected(ValueError):
    """A successful HTTP response failed native validation. Never expose its raw fields."""

    def __init__(self, model, reason, finish=None, raw_calls=None):
        super().__init__(reason)
        safe_model = isinstance(model, str) and re.fullmatch(r"[\w:./-]{1,160}", model) and "://" not in model
        self.model = model if safe_model else "unknown"
        self.receipt = {"reason": reason,
                        "finish_reason": finish if finish in ("tool_calls", "stop", "length", "content_filter") else "unknown",
                        "call_count": len(raw_calls) if isinstance(raw_calls, list) else 0}


@dataclass(frozen=True, slots=True)
class LLMToolCall:
    id: str
    name: str
    arguments: str

    def parsed_arguments(self) -> dict:
        if not isinstance(self.arguments, str):
            raise ValueError("tool arguments must be a JSON object string")
        obj = json.loads(self.arguments, object_pairs_hook=_object, parse_constant=_nonfinite)
        if not isinstance(obj, dict):
            raise ValueError("tool arguments must decode to an object")
        json.dumps(obj, allow_nan=False)
        return obj

    def wire(self) -> dict:
        return {"id": self.id, "type": "function", "function": {"name": self.name, "arguments": self.arguments}}


def _parse_calls(raw, names, seen):
    if not isinstance(raw, list) or not raw:
        raise ValueError("native response requires at least one tool call")
    calls = []
    for item in raw:
        fn = item.get("function") if isinstance(item, dict) and item.get("type") == "function" else None
        if not isinstance(fn, dict):
            raise ValueError("invalid native function call")
        call = LLMToolCall(item.get("id"), fn.get("name"), fn.get("arguments"))
        if (not isinstance(call.id, str) or not call.id.strip() or len(call.id) > 256 or call.id in seen
                or not isinstance(call.name, str) or call.name not in names):
            raise ValueError("invalid, unknown or repeated native tool call")
        call.parsed_arguments()
        seen.add(call.id)
        calls.append(call)
    return tuple(calls)


@dataclass(frozen=True, slots=True, init=False)
class NativeToolRequest:
    """Immutable wire snapshot: caller mutations cannot change budgeted schemas/history."""
    _serialized: str
    _names: frozenset
    _used_ids: frozenset

    def __init__(self, tools, messages=(), tool_choice="auto", parallel_tool_calls=True):
        names, used, pending = set(), set(), set()
        if not isinstance(tools, (tuple, list)) or not tools or type(parallel_tool_calls) is not bool:
            raise ValueError("invalid native tool configuration")
        for tool in tools:
            fn = tool.get("function") if isinstance(tool, dict) and tool.get("type") == "function" else None
            name = fn.get("name") if isinstance(fn, dict) else None
            if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) or name in names
                    or not isinstance(fn.get("parameters"), dict) or fn["parameters"].get("type") != "object"):
                raise ValueError("invalid or duplicate native function definition")
            names.add(name)
        if tool_choice not in ("auto", "required", "none") and not any(
                tool_choice == {"type": "function", "function": {"name": name}} for name in names):
            raise ValueError("invalid native tool choice")
        if not isinstance(messages, (list, tuple)):
            raise ValueError("native history must be assistant/tool messages")
        for msg in messages:
            role = msg.get("role") if isinstance(msg, dict) else None
            if (role == "assistant" and not pending and set(msg) <= {"role", "content", "tool_calls"}
                    and (msg.get("content") is None or isinstance(msg["content"], str))):
                pending.update(c.id for c in _parse_calls(msg.get("tool_calls"), names, used))
            elif (role == "tool" and set(msg) == {"role", "tool_call_id", "content"}
                    and isinstance(msg["tool_call_id"], str) and msg["tool_call_id"] in pending
                    and isinstance(msg["content"], str)):
                pending.remove(msg["tool_call_id"])
            else:
                raise ValueError("invalid or unpaired native tool history")
        if pending:
            raise ValueError("missing native tool result")
        encoded = json.dumps(dict(tools=tools, messages=messages, tool_choice=tool_choice,
                                  parallel_tool_calls=parallel_tool_calls), ensure_ascii=False,
                             allow_nan=False, separators=(",", ":"))
        object.__setattr__(self, "_serialized", encoded)
        object.__setattr__(self, "_names", frozenset(names))
        object.__setattr__(self, "_used_ids", frozenset(used))

    @property
    def tools(self):
        return json.loads(self._serialized)["tools"]

    @property
    def messages(self):
        return json.loads(self._serialized)["messages"]

    @property
    def tool_choice(self):
        return json.loads(self._serialized)["tool_choice"]

    @property
    def parallel_tool_calls(self):
        return json.loads(self._serialized)["parallel_tool_calls"]

    def size_bytes(self):
        return len(self._serialized.encode("utf-8"))

    def apply(self, payload):
        fields = json.loads(self._serialized)
        payload["messages"].extend(fields.pop("messages"))
        payload.update(fields)

    def validate_calls(self, raw):
        return _parse_calls(raw, self._names, set(self._used_ids))

    @staticmethod
    def decode_http_body(response, *, model):
        """Called only after HTTP status acceptance; transport failures are not model receipts."""
        try:
            data = response.json()
        except (ValueError, RecursionError):
            raise NativeResponseRejected(model, "invalid_json") from None
        if not isinstance(data, dict):
            raise NativeResponseRejected(model, "invalid_envelope")
        return data

    def parse_response(self, data, *, model):
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise NativeResponseRejected(model, "invalid_envelope")
        choice = choices[0]
        msg = choice.get("message")
        finish = choice.get("finish_reason")
        raw_calls = msg.get("tool_calls") if isinstance(msg, dict) else None

        def reject(reason):
            return NativeResponseRejected(model, reason, finish, raw_calls)

        if (finish not in ("tool_calls", "stop") or not isinstance(msg, dict)
                or msg.get("role") != "assistant" or msg.get("refusal")):
            raise reject("incomplete_response")
        content = msg.get("content")
        if content is not None and not isinstance(content, str):
            raise reject("invalid_content")
        if raw_calls in (None, []) and finish == "stop" and content and content.strip():
            calls = ()
        else:
            try:
                calls = self.validate_calls(raw_calls)
            except (ValueError, RecursionError):
                raise reject("invalid_tool_calls") from None

        selection = self.tool_choice
        if ((selection == "none" and calls) or (selection == "required" and not calls)
                or (isinstance(selection, dict) and (not calls or any(c.name != selection["function"]["name"] for c in calls)))
                or (len(calls) > 1 and not self.parallel_tool_calls)):
            raise reject("tool_choice_mismatch")
        return content or "", calls
