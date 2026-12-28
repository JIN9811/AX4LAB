"""Local-only reviews for typed Live Chat suggestions. Never dispatch a model command."""
import asyncio
from dataclasses import dataclass
import logging
import re
from secrets import compare_digest, token_hex
from time import monotonic
from typing import Literal

from fastapi import HTTPException, Request, Response
from pydantic import Field, StrictBool

from app.device_selection import ensure_idle, local
from app.live_conversation import Scope, check
from app.settings_fabrication import PrinterReconciliationRequired
from backends.chat_cards import SettingsSuggestion
from orchestrator.approval_binding import fingerprint
from orchestrator.experimental_setup import SetupConflict, SetupValidationError
from orchestrator.settings_setup import confirm_settings, review_settings
from orchestrator.setup_application import pending_setup_blocks
from workspaces.settings import Preview, SettingGroup, VerificationError

_LOG = logging.getLogger(__name__)
_COOKIE = "ax4lab_settings_operator"
_TTL = 300
_PATH = "/api/planning/chat/settings"
_LOCAL_PATH = re.compile(r"(?i)(?:file://|[a-z]:[\\/](?!/)|\\\\[^\\]+\\|(?<![\w/])(?:~|\.\.?)?/(?!/)\S+)")
_QUOTED = re.compile(r"""["`“”‘’「」『』{}]|(?<!\w)'|^\s*>|</?\w+>""", re.M)


class Ticket(Scope):
    ticket: str = Field(pattern=r"^[a-f0-9]{64}$")
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class Select(Ticket):
    group: str = Field(min_length=1, max_length=96)
    target: str = Field(min_length=1, max_length=256)
    scope: Literal["workspace_default", "next_run"] | None = None


class Confirm(Ticket):
    confirmed: StrictBool


def _local(request):
    local(request)
    if request.headers.getlist("origin") != [f"{request.url.scheme}://{request.url.netloc}"]:
        raise HTTPException(403, "Use the local operator interface.")


def check_remote_text(text):
    if _LOCAL_PATH.search(text):
        raise HTTPException(422, "Remove local file paths before sending to a remote model.")


def _setup_snapshot(owner):
    store = getattr(owner, "_experimental_setup_store", None)
    if store and owner._experimental_setup_session == owner._planning_session_id:
        return store.preview_snapshot()
    return None


def _pending(snapshot, group, target, current):
    if not snapshot:
        return {}
    for block in pending_setup_blocks(snapshot):
        record = block["confirmed_values"].get("settings." + group.key)
        if record and record["target"] == target:
            return {k: v for k, v in record["values"].items() if k in current}
    return {}


# These checks validate evidence for a typed suggestion, never dispatch a command.
_SCOPES = {
    "workspace_default": ("workspace default", "saved default", "기본값", "기본 설정"),
    "next_run": ("next run", "next experiment", "this run only", "this experiment only",
                 "이번 실험만", "이번 실험에만", "다음 실험", "다음 실행", "이번 실행만"),
}
_ONE_RUN = r"이번\s*(?:(?:1\s*)?런|실험|실행)(?:에)?만"
_LOWER_BED = re.compile(
    _ONE_RUN + r"\s+(?:(?:왼쪽|오른쪽)\s+)?(?:3DP-\d+P-)?\d{3,}\s*번?\s*프린터(?:의)?\s+"
    r"(?:출력\s*후\s*동작\s+)?post_print_action(?:을|은)?\s+lower_bed(?:로)?\s+"
    r"(?:설정|변경)해(?:\s*(?:줘|주세요))?[.!]?", re.I,
)


def literal_finish(message):
    """A complete literal assignment can enter review without a model handoff."""
    if _LOWER_BED.fullmatch(message.strip()):
        return dict(operation="propose_settings", group="printer.autoejection", scope="next_run",
                    patch={"post_print_action": "lower_bed"})
    return None


_NUMBER = re.compile(r"(?<![A-Za-z0-9.])[-+]?(?:\d*\.)?\d+(?:[eE][+-]?\d+)?(?!\d|[dD][pP])")
_CELSIUS = re.compile(r"\s*(?:(?:°\s*C|℃|C|degrees?\s+Celsius)(?![a-z])|도)", re.I)
_UNIT = re.compile(r"\s*(%|(?:mm/s|mm|hz|fps|cycles|s|°F)(?![a-z]))", re.I)
_EJECTION_LABEL = r"(?:\b(?:auto[\s_-]?)?eject(?:ion)?\b|(?:자동\s*)?배출)"
_HEAT_PREFIX = re.compile(
    _EJECTION_LABEL + r"(?:\s*(?:시|용))?(?:\s*(?:bed|베드))?(?:\s*(?:temp(?:erature)?|온도))?"
    r"\s*(?:at|to|of|[:=]|을|를|은|는|에)?\s*$", re.I)
_HEAT_SUFFIX = re.compile(r"\s*(?:for|에서|로)\s*(?:the\s+)?" + _EJECTION_LABEL, re.I)
_OTHER_HEAT = re.compile(r"nozzle|hot[\s_-]*end|chamber|(?:first|1st)[\s_-]*layer|"
                         r"노즐|핫엔드|챔버|(?:첫|1)\s*(?:층|레이어)", re.I)


def _scope_evidence(message):
    normalized = " ".join(message.casefold().replace("_", " ").split())
    normalized = re.sub(r"(?<!\w)" + _ONE_RUN + r"(?!\w)", "이번 실험에만", normalized)
    # A prohibition against changing the saved default is not a second requested scope.
    normalized = re.sub(r"기본(?:값| 설정)(?:을|은|는)?\s*(?:변경|저장|수정)"
                        r"(?:(?:이나|과| 및) [가-힣 ]{1,20}(?:은|는))?\s*하지\s*(?:마|말)", " ", normalized)
    words = " " + re.sub(r"[^a-z가-힣]+", " ", normalized) + " "
    return {scope for scope, aliases in _SCOPES.items()
            if any((alias in normalized if not alias.isascii() else f" {alias} " in words)
                   for alias in aliases)}


def _number_evidence(key, value, message, quote, descriptors):
    numbers = list(_NUMBER.finditer(message))
    field = next((field for spec in descriptors for field in spec["fields"] if field["key"] == key), None)
    unit = (field or {}).get("unit", "").casefold()

    def measurement(text, match):
        if _CELSIUS.match(text, match.end()):
            return "°c"
        suffix = _UNIT.match(text, match.end())
        return suffix.group(1).casefold() if suffix else ""

    if key == "ejection_bed_c":
        # Validate the phrase surrounding the actual measurement, not a model-selected
        # substring. Even the only temperature in the question can belong to the nozzle.
        temperatures = [(n, suffix) for n in numbers if (suffix := _CELSIUS.match(message, n.end()))]
        if len(temperatures) != 1 or _OTHER_HEAT.search(message):
            return False
        number, suffix = temperatures[0]
        if float(number.group()) != value or not (
            _HEAT_PREFIX.search(message, 0, number.start()) or _HEAT_SUFFIX.match(message, suffix.end())
        ):
            return False
    if quote and quote not in message:
        return False
    evidence = quote or message
    matches = list(_NUMBER.finditer(evidence))
    if len(matches) != 1 or float(matches[0].group()) != value:
        return False
    if len(numbers) != 1:
        # Multiple measurements need a matching option-specific phrase, not a bare digit.
        if not quote or _NUMBER.fullmatch(quote):
            return False
        if unit and measurement(quote, matches[0]) != unit:
            return False
    # Inspect the source suffix too: a quote ending before "%" cannot turn speed into Hz.
    return any(float(n.group()) == value and (not field or measurement(message, n) in ("", unit))
               for n in numbers)


def _grounded(details, operation, message, descriptors):
    suggestion = SettingsSuggestion.model_validate(details)
    if suggestion.operation != operation:
        raise ValueError

    def supplied(key, value):
        quote = suggestion.evidence.get(key, "").strip()
        if quote:
            return quote in message
        words = str(value).casefold().replace("_", " ")
        return words in message.casefold().replace("_", " ")

    for key, value in suggestion.patch.items():
        if type(value) in (float, int):
            if not _number_evidence(key, value, message, suggestion.evidence.get(key, "").strip(), descriptors):
                raise ValueError
        elif not supplied(key, value):
            raise ValueError
    explicit_scopes = _scope_evidence(message)
    if suggestion.scope and explicit_scopes != {suggestion.scope}:
        if any(spec["key"] == suggestion.group and suggestion.scope not in spec["scopes"]
               for spec in descriptors):
            raise ValueError  # Unsupported scope must never become the only available default.
        suggestion.scope = None
    return suggestion, explicit_scopes


def _options(registry, descriptors, suggestion, explicit_scopes):
    groups = {}
    for spec in descriptors:
        if suggestion.group and suggestion.group != spec["key"]:
            continue
        group = registry.get(spec["key"])
        editable = {field["key"] for field in spec["fields"] if field["access"] == "review"}
        if suggestion.patch.keys() - editable - set(spec.get("target_specific_keys", ())):
            continue
        if explicit_scopes.difference(group.scopes):
            # An omitted or ungrounded model scope cannot authorize a default-only target.
            if suggestion.group:
                raise ValueError
            continue
        targets = [{"id": row["id"], "label": row["label"]} for row in group.targets()]
        if targets:
            groups[group.key] = (group, targets)
    if not groups:
        raise ValueError
    return groups


@dataclass
class Choice:
    suggestion: SettingsSuggestion
    groups: dict


@dataclass
class Review:
    group: SettingGroup
    preview: Preview
    setup: dict | None
    setup_revision: int | None


@dataclass
class Entry:
    owner: object
    key: tuple
    expires: float
    ticket: str
    digest: str
    data: Choice | Review


class Reviews:
    """One short-lived review per local browser, owned by this app's event loop."""

    def __init__(self, get_owner):
        self.get_owner = get_owner
        self.entries = {}

    def begin(self, request, owner, turn):
        try:
            _local(request)
        except HTTPException:
            return False
        self.entries.pop(request.cookies.get(_COOKIE), None)
        return (getattr(owner, "_settings_registry", None) is not None
                and turn.mode == "chat" and not turn.attachment and not turn.lookup
                and not any(item.source for item in turn.history)
                and not _QUOTED.search(turn.message))

    def _publish(self, request, response, owner, scope, card, data):
        if owner is not self.get_owner():
            raise HTTPException(409, "The operator context changed.")
        check(owner, request, scope, system=False)
        now = monotonic()
        self.entries = {k: v for k, v in self.entries.items() if v.expires > now}
        if len(self.entries) >= 128:
            raise HTTPException(429, "Too many outstanding reviews.")
        operator, ticket = token_hex(32), token_hex(32)
        digest = fingerprint([ticket, scope.key(), card])
        key = scope.key() + (getattr(owner._state, "active_session_id", None),)
        self.entries[operator] = Entry(owner, key, now + _TTL, ticket, digest, data)
        response.set_cookie(_COOKIE, operator, httponly=True, secure=request.url.scheme == "https",
                            samesite="strict", path="/api/planning/chat", max_age=_TTL)
        return {**card, "ticket": ticket, "digest": digest}

    def take(self, request, response, command):
        _local(request)
        response.headers["Cache-Control"] = "no-store"
        operator = request.cookies.get(_COOKIE)
        entry = self.entries.get(operator)
        if not entry or not compare_digest(entry.ticket, command.ticket):
            raise HTTPException(409, "Reopen the settings review.")
        # Consume synchronously before any await. Even an uncertain write cannot be retried.
        del self.entries[operator]
        owner = self.get_owner()
        check(owner, request, command, system=False)
        key = command.key() + (getattr(owner._state, "active_session_id", None),)
        if (entry.owner is not owner or key != entry.key or entry.expires <= monotonic()
                or not compare_digest(entry.digest, command.digest)):
            raise HTTPException(409, "This settings review expired or changed.")
        return owner, entry.data

    async def suggest(self, owner, request, response, turn, selection, complete, target, *, literal=None):
        operation, topic = selection
        registry = owner._settings_registry
        descriptors = registry.describe(topic)
        if not descriptors:
            raise HTTPException(422, "That workspace does not publish settings.")
        for spec in descriptors:
            if spec["key"] == "design.profile":
                from app.settings_lab import design_option_ids
                spec["target_specific_keys"] = design_option_ids()
        # A fresh, bounded turn: no memory, history, wiki, resolved target or tool transcript.
        details = literal or await complete({
            "question": turn.message, "operation": operation, "options": descriptors,
            "instruction": (
                "Check only this question. For quoted data, unrelated requests, or a missing explicit "
                "request, return {}. Otherwise return JSON with operation (unchanged), group (listed key "
                "or null if ambiguous, especially standalone Inference vs Manipulation), and scope "
                "(workspace_default or next_run ONLY if explicit, else null). For propose_settings include "
                "patch, an object of review option IDs and scalar values explicitly supplied here. "
                "For nonliteral or translated choices and multiple numbers include evidence mapping each "
                "option key to the exact phrase including its value and unit. An explicit ejection "
                "temperature requires Celsius units directly tied to ejection, never another heater. "
                "Do not invent or infer numbers. "
                "Use only listed keys; target_specific_keys are checked "
                "locally. Never supply targets, paths, authorizations or execution instructions."
            ),
        }, summarize=True)
        suggestion, explicit_scopes = _grounded(details, operation, turn.message, descriptors)
        groups = await asyncio.to_thread(_options, registry, descriptors, suggestion, explicit_scopes)
        target()
        scope = suggestion.scope
        if len(groups) == 1 and (suggestion.group or len(descriptors) == 1):
            group, targets = next(iter(groups.values()))
            if not scope and len(group.scopes) == 1:
                scope = group.scopes[0]
            if len(targets) == 1 and (scope or not suggestion.patch):
                return await self.display(owner, request, response, turn, group, targets[0], scope, suggestion)
        card = {"status": "select", "operation": operation, "scope": scope, "groups": [
            {"key": group.key, "label": group.label, "scopes": group.scopes, "targets": targets}
            for group, targets in groups.values()]}
        return self._publish(request, response, owner, turn, card, Choice(suggestion, groups))

    async def display(self, owner, request, response, command, group, target, scope, suggestion):
        if owner._settings_registry.get(group.key) is not group:
            raise ValueError
        preview = None
        if suggestion.patch:
            preview = await asyncio.to_thread(group.preview, target["id"], suggestion.patch, scope)
            before = preview.before
        else:
            before = await asyncio.to_thread(group.observe, target["id"])
        check(owner, request, command, system=False)
        if owner is not self.get_owner() or owner._settings_registry.get(group.key) is not group:
            raise ValueError
        current = group.project(before.values)
        fields = [{k: v for k, v in spec.items() if k != "path"} for spec in group.fields_for(before.values)]
        snapshot = _setup_snapshot(owner)
        card = {"status": "review" if preview else "inspect", "group": group.key, "label": group.label,
                "target": target, "scope": scope, "fields": fields, "current": current,
                "pending": _pending(snapshot, group, target["id"], current),
                "changes": preview.changes if preview else {}, "warnings": preview.warnings if preview else []}
        if not preview:
            return card
        setup = review_settings(owner, preview) if scope == "next_run" else None
        revision = snapshot["revision"] if snapshot else None
        return self._publish(request, response, owner, command, card, Review(group, preview, setup, revision))


def _audit(status, preview, revision):
    _LOG.info("settings outcome=%s group=%s target_ref=%s keys=%s scope=%s revision=%s",
              status, preview.group, fingerprint(preview.before.target), sorted(preview.changes),
              preview.scope, revision)


async def _confirm_next_run(owner, setup):
    """A validated setting may refresh the draft. Never confirm or run that draft."""
    from app import lower_bed_review, planning_recovery
    errors = (OSError, ValueError, KeyError, TypeError, RuntimeError,
              SetupConflict, SetupValidationError, HTTPException)
    try:
        pending = lower_bed_review.capture(owner, setup["preview"], setup["setup_revision"])
    except errors:
        pending = None
        _LOG.warning("Current ORC draft could not be compared before printer setup.")
    result = await confirm_settings(owner, setup)
    # A committed setting must never be reported as rejected because the
    # independently reviewed session changed while the owner applied it.
    if pending:
        try:
            if lower_bed_review.refresh(owner, pending, result):
                if getattr(owner, "_research_checkpoint_token", None) and planning_recovery._idle_for_research(owner):
                    dialogue = owner._research_dialogue
                    if planning_recovery.start_turn(dialogue):
                        planning_recovery.finish_turn(dialogue, consumed=False)
                _LOG.info("Refreshed existing-specimen review at revision %s", result["revision"])
        except errors:
            _LOG.warning("Printer setting recorded. Refresh the Live plan before admission.")
    return result


def register(router, get_owner):
    reviews = Reviews(get_owner)

    @router.post(_PATH + "/cancel")
    async def cancel(request: Request, response: Response, command: Ticket):
        reviews.take(request, response, command)
        return {"status": "cancelled"}

    @router.post(_PATH + "/review")
    async def select(request: Request, response: Response, command: Select):
        owner, choice = reviews.take(request, response, command)
        if not isinstance(choice, Choice) or command.group not in choice.groups:
            raise HTTPException(409, "Select an offered workspace.")
        group, targets = choice.groups[command.group]
        target = next((row for row in targets if row["id"] == command.target), None)
        scope = choice.suggestion.scope or command.scope
        if (not target or (command.scope and command.scope != scope) or (scope and scope not in group.scopes)
                or (choice.suggestion.patch and not scope)):
            raise HTTPException(422, "Select an available target and scope.")
        try:
            card = await reviews.display(owner, request, response, command, group, target, scope, choice.suggestion)
            return {"settings": card}
        except (ValueError, OSError, SetupConflict, SetupValidationError):
            raise HTTPException(409, "Check the target, options and pending setup. Request a fresh review.") from None

    @router.post(_PATH + "/apply")
    async def apply(request: Request, response: Response, command: Confirm):
        if not command.confirmed:
            raise HTTPException(422, "Explicitly confirm the displayed settings first.")
        owner, review = reviews.take(request, response, command)
        if not isinstance(review, Review):
            raise HTTPException(409, "Review the selected settings first.")
        preview = review.preview
        revision = preview.before.revision
        try:
            ensure_idle(owner)
            if (owner._state.run_metadata.get("approval_blocked_stage")
                    or any(getattr(owner._state, flag, False) for flag in
                           ("stop_requested", "safe_stop_requested", "emergency_stop_requested"))):
                raise ValueError
            devices = getattr(request.app.state, "experiment_devices", None)
            if not devices or devices.busy() or owner._settings_registry.get(preview.group) is not review.group:
                raise ValueError
            if preview.scope == "next_run":
                result = await _confirm_next_run(owner, review.setup)
                status, revision = result["status"], result["revision"]
            else:
                if (_setup_snapshot(owner) or {}).get("revision") != review.setup_revision:
                    raise ValueError
                saved = review.group.apply(preview)
                status, revision = "saved", saved.revision
        except PrinterReconciliationRequired:
            _audit("reconciliation_required", preview, revision)
            raise HTTPException(409, "PRINTER_RECONCILIATION_REQUIRED") from None
        except (ValueError, SetupConflict, SetupValidationError, HTTPException):
            _audit("rejected", preview, revision)
            raise HTTPException(409, "Settings changed or are busy. Request a fresh review.") from None
        except (VerificationError, OSError):
            status = "unknown"
        _audit(status, preview, revision)
        return {"status": status}

    reviews.handlers = {"settings_apply": (Confirm, apply), "settings_review": (Select, select),
                        "settings_cancel": (Ticket, cancel)}
    return reviews
