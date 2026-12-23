"""Interpret a named printer as a constraint on the reviewed workcell.

Selection does not change the fleet, authorize a finish or issue a device request.
"""

import re


class PrinterReview(ValueError):
    """A corrective message with no private connection details."""


KEY = "requested_printer"
_IGNORE = re.compile(
    r"[?？]|이전\s*(?:실험|작업|런)|지난|어제|취소|말고|제외|대신|예시|하지\s*마|이력|"
    r"\b(?:not|previous|yesterday|example|cancel|instead of|without(?!\s+(?:printing|supports?)\b))\b",
    re.I,
)
_NOT_UNIT = (
    r"(?![\d-]|\.\d|\s*(?:×|[x*]\s*\d|°|℃|mm|kg|cm|g\b|분|시간|개|회|도|대|번째|번\s*(?:작업|시험|시편)))"
)
_MACHINE = re.compile(
    r"(?<![\w.-])(?:3DP-\d+P-(?P<label>\d{3,})(?![a-z0-9_-])|"
    r"(?:(?:프린터|printer)(?:는요|는|를|로)?\s*[:=#]?\s*)(?P<prefix>\d{3,})"
    r"(?!,\d)" + _NOT_UNIT + r"|"
    r"(?P<suffix>\d{3,})(?=\s*(?:프린터|번(?!째)(?:에서|으?로|"
    r"(?:에|만|을|은|는)?\s*(?:프린터|출력|미출력|픽업|베드|하강|사용|선택|진행|설정|둘\s*다|모두|$)))))",
    re.I,
)
_OTHER_ID = re.compile(
    r"(?:시편|작업|후보|시험|런|샘플|specimen|job|run|sample|test)\s*#?\s*"
    r"(?:\d+\s*번?\s*(?:이나|나|또는|랑|하고|과|와|,|or|and)\s*)?$",
    re.I,
)
_AUTO = re.compile(r"프린터\s*(?:는|를)?\s*자동\s*(?:배정|선택)|\bauto(?:matic)? printer selection\b", re.I)


_PAIR = re.compile(
    r"(?<![\w.-])(?:(?P<prefix>프린터|printers?)\s*)?(?P<first>\d{3,})(?:\s*번)?"
    r"\s*(?P<join>과|와|및|,|·|&|and|또는|아니면|or)\s*(?:프린터|printers?)?\s*"
    r"(?P<second>\d{3,})" + _NOT_UNIT + r"(?:\s*번)?(?:에서|에|을|으로)?\s*"
    r"(?P<use>프린터|printers?|두\s*대|병렬|모두|둘\s*다|동시|출력|사용|선택)?",
    re.I,
)
_ALTERNATIVE = re.compile(r"또는|아니면|중\s*(?:하나|한\s*대)|\b(?:or|either)\b", re.I)


SLICER_FIELDS = ("printer_model", "printer_profile", "slicer_profile_hint")


def mentions_bed(message):
    return bool(_MACHINE.search(message) or _PAIR.search(message))


def _bed_numbers(value):
    """Accept only a label, station number or list of station numbers."""
    remainder = re.sub(
        r"3DP-\d+P-|프린터|printers?|\d{3,}|번|과|와|및|and|[ ,·&/]", "", str(value), flags=re.I
    )
    if not remainder:
        return set(re.findall(r"\d{3,}", str(value)))
    return set()


def echoed_station(choice, key, value, quote):
    """A model may copy an operator's bed number into a slicer field."""
    if key == KEY:
        # A subsequent model call sees the previous review. An exact label
        # echo is redundant, and cannot contribute an ID, revision or station.
        label = choice.get("label")
        if (
            label
            and value == {"label": label}
            and (
                label.casefold() in quote.casefold()
                or _bed_numbers(label).intersection(re.findall(r"\d{3,}", quote))
            )
        ):
            return True
        raise PrinterReview("Only a registered name in this request can select a printer.")
    if key not in SLICER_FIELDS:
        return False
    ids = _bed_numbers(value)
    if not ids:
        if choice and str(value).casefold() not in quote.casefold():
            raise PrinterReview("Quote the slicer model separately from the printer number.")
        return False
    profiles = choice.get("profiles", [choice])
    selected = set().union(*(_bed_numbers(row.get("label", "")) for row in profiles))
    if not ids <= selected or not ids <= set(re.findall(r"\d{3,}", quote)):
        raise PrinterReview("Use a registered printer number for the bed and a model name for slicing.")
    return True


def _profiles(owner):
    from device_bridges.printer_fleet.dispatch import snapshot

    try:
        manager = owner._bound_printer(None)
        policy = snapshot(manager)
        return manager.config.profiles, policy
    except (KeyError, AttributeError, OSError, TypeError, ValueError) as exc:
        raise PrinterReview("Check the registered printer fleet before choosing a bed.") from exc


def _selection(profiles, policy, selected):
    p = profiles.get(selected)
    if (
        not p
        or not p.enabled
        or not p.verified
        or p.read_only
        or not p.station
        or selected not in policy["allowed_profile_ids"]
        or (policy["policy"] != "auto" and selected != policy["active_profile_id"])
    ):
        raise PrinterReview("The named printer is outside the available fleet for this run.")
    return {"profile_id": selected, "label": p.label, "station": p.station, "revision": p.revision}


def hide_numbers(message):
    """Keep a named machine out of the specimen and printer counts."""

    def mask(match):
        token = match.lastgroup
        start, end = match.span(token)
        return match[0][: start - match.start()] + "#" + match[0][end - match.start() :]

    return _MACHINE.sub(mask, message)


def spoken(owner, message):
    if _IGNORE.search(message):
        message = re.split(r"이번(?:에는|엔|\s*실험(?:은|에는)?)|\bthis (?:time|run)\b", message, flags=re.I)[
            -1
        ]
    if _IGNORE.search(message):
        return {}
    matches = [
        m for m in _MACHINE.finditer(message) if not (m["suffix"] and _OTHER_ID.search(message[: m.start()]))
    ]
    pair = next(
        (
            m
            for m in _PAIR.finditer(message)
            if (m["prefix"] or m["use"]) and not _OTHER_ID.search(message[: m.start()])
        ),
        None,
    )
    auto = _AUTO.search(message)
    if (pair or matches) and _ALTERNATIVE.search(message):
        raise PrinterReview("Choose one printer or request both printers together.")
    if not matches and not auto and not pair:
        return {}
    profiles, policy = _profiles(owner)
    if auto and not matches and not pair:
        if policy["policy"] != "auto":
            raise PrinterReview("Select automatic printer assignment in the fleet first.")
        return {KEY: {"policy": "auto"}}
    selected = set()
    names = [(m.group() if m["label"] else "", m["prefix"] or m["suffix"]) for m in matches]
    if pair:
        names += [("", pair["first"]), ("", pair["second"])]
    for label, number in names:
        ids = [
            key
            for key, p in profiles.items()
            if (
                p.label.strip().casefold() == label.casefold()
                if label
                else re.search(r"(?:^|[-_\s])" + number + r"$", p.label.strip())
            )
        ]
        if len(ids) != 1:
            raise PrinterReview("Specify one unambiguous registered printer label.")
        selected.add(ids[0])
    if (
        not auto
        and len(selected) == 2
        and (
            pair
            or re.search(
                r"및|프린터\s*두|동시|둘\s*다|각각|병렬|모두|\b(?:both|and|parallel)\b", message, re.I
            )
        )
    ):
        return {KEY: _pair(profiles, policy, selected)}
    if auto or len(selected) != 1:
        raise PrinterReview("Review the printer choice. Use automatic printer assignment for multiple beds.")
    return {KEY: _selection(profiles, policy, selected.pop())}


def _pair(profiles, policy, ids):
    if (
        policy["policy"] != "auto"
        or len(ids) != 2
        or any(not isinstance(k, str) for k in ids)
        or len(set(ids)) != 2
    ):
        raise PrinterReview("Choose two registered printers with automatic assignment enabled.")
    rows = [_selection(profiles, policy, k) for k in sorted(ids)]
    if rows[0]["station"] == rows[1]["station"]:
        raise PrinterReview("Choose printers with independent pickup stations.")
    return {"policy": "auto", "profiles": rows}


def requested(owner, values):
    """Re-evaluate on preview and admission, including restored conversations."""
    if KEY not in values:
        return {}
    choice = values[KEY]
    if any(_bed_numbers(values.get(k, "")) for k in SLICER_FIELDS):
        raise PrinterReview("A printer number cannot replace the slicer model. Review the printer again.")
    profiles, policy = _profiles(owner)
    if choice == {"policy": "auto"} and policy["policy"] == "auto" and not values.get("printer_profile_id"):
        return dict(choice)
    if isinstance(choice, dict) and isinstance(choice.get("profiles"), list):
        ids = [row.get("profile_id") for row in choice["profiles"] if isinstance(row, dict)]
        if (
            values.get("existing_specimen")
            or values.get("printer_profile_id")
            or values.get("parallel_printers") != 2
            or choice != _pair(profiles, policy, ids)
        ):
            raise PrinterReview("Review this printer pair and both pickup routes again.")
        return dict(choice)
    target = choice.get("profile_id") if isinstance(choice, dict) else None
    if not isinstance(target, str) or choice != _selection(profiles, policy, target):
        raise PrinterReview("The registered printer changed. Review the printer and pickup again.")
    if values.get("parallel_printers", 1) != 1 or values.get("printer_profile_id") not in (None, "", target):
        raise PrinterReview("A single named printer conflicts with the requested route or printer count.")
    return dict(choice)


def defaults(controller, constraints):
    """Use one printer's preparation settings without changing fleet selection."""
    choice = requested(controller, constraints)
    target = choice.get("profile_id")
    if not target:
        return controller._validated_printer_defaults(paths=controller._paths)
    values = controller._validated_printer_defaults(paths=controller._paths, profile_id=target)
    saved = constraints.get("printer_selection")
    if saved and saved != values.get("printer_selection"):
        raise PrinterReview("Printer settings changed. Review this run before preparing the print.")
    return values


def match(choice, routes):
    if choice.get("profiles"):
        expected = {(item["profile_id"], item["station"]) for item in choice["profiles"]}
        if len(routes) != 2 or {(r["printer"], r["station"]) for r in routes} != expected:
            raise PrinterReview("The workcell must use both printers and their reviewed pickup stations.")
        return
    if not choice.get("profile_id"):
        return
    if (
        len(routes) != 1
        or routes[0].get("printer") != choice["profile_id"]
        or routes[0].get("station") != choice["station"]
    ):
        raise PrinterReview("The workcell must use the same printer and pickup station as the plan in Chat.")


def restrict(view, choice, confirmed_target):
    """Keep an existing approval independent. A different confirmed bed needs a new review."""
    if not choice:
        return
    view[KEY] = choice
    if choice.get("profiles"):
        ids = {item["profile_id"] for item in choice["profiles"]}
        routes = [r for r in view.get("routes", []) if r["printer"] in ids]
        match(choice, routes)
        if confirmed_target and confirmed_target not in ids:
            raise PrinterReview("Review the Lower Bed choice for the same printer pair.")
        view.update(routes=routes, task=routes[0]["task"])
        return
    if not choice.get("profile_id"):
        return
    target = choice["profile_id"]
    if confirmed_target and confirmed_target != target:
        raise PrinterReview("Confirm Lower Bed for the same printer in Chat and review the workcell again.")
    routes = [r for r in view.get("routes", []) if r["printer"] == target]
    match(choice, routes)
    view.update(routes=routes, task=routes[0]["task"])
