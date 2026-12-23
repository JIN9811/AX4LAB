"""Shared, non-actuating interpretation of the supplied-specimen workflow."""

import re


def separate_request(text):
    """Distinguish a different experiment from a reference to the current specimen."""
    return bool(re.search(
        r"(?:새(?:로운)?|다른|별도(?:의)?|다음)\s*(?:실험|시험|런|시편|계획)|새로\s*(?:시작|계획)|"
        r"\b(?:new|another|different|next|separate)\s+(?:experiment|test|run|specimen|sample|plan)\b",
        text, re.I))


def empty_bed_request(text):
    """A no-print bed request selects the existing intake for review only."""
    if re.search(
        r"말고|아니라|하지\s*마|대신|어제|지난|이전\s*(?:런|작업)|[?？]|"
        r"이유|알려|가능해|가능한|어떻게|왜|취소|문제|오류|실패|"
        r"\b(?:not|instead|previous|yesterday|cancel|why|how|can|could|error|failed)\b",
        text,
        re.I,
    ):
        return False
    return bool(
        re.search(
            r"(?:미\s*출력|출력\s*(?:없이|생략|안\s*하고))\s*(?:후\s*)?"
            r"(?:베드(?:만|를|는)?\s*)?(?:하강|내려|내리)|"
            r"\b(?:no[- ]print|without printing)\s+(?:bed lowering|lower (?:the )?bed)\b|"
            r"\blower(?:ing)? (?:the )?bed without printing\b",
            text,
            re.I,
        )
    )
