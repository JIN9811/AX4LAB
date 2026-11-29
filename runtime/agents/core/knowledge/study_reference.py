"""Select registered research evidence without exposing stored workflow topology or results."""
import re
import unicodedata


def _normalize(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _mentions(query, anchor):
    if not isinstance(anchor, str) or not anchor.strip():
        return False
    term = _normalize(anchor)
    # Korean case particles may attach directly; ASCII identifiers must remain whole tokens.
    end = r"(?![a-z0-9_])" if term[-1].isascii() else ""
    return re.search(r"(?<![a-z0-9_])" + re.escape(term) + end, query) is not None


def retrieve_studies(query, studies, *, owner):
    """Return reviewed, typed measurements and design bounds for locally registered sources."""
    if len(studies) > 32 or not isinstance(query, str) or len(query) > 12000:
        raise ValueError("The study lookup exceeds the route review budget.")
    query = _normalize(query)
    sources = []
    for source_id, study in sorted(studies.items()):
        facts = study["facts"]
        anchors = (source_id, study["title"], facts.get("geometry"), facts.get("method"), *study["aliases"])
        if any(_mentions(query, anchor) for anchor in anchors):
            if not re.fullmatch(r"[0-9a-f]{64}", study["revision"]):
                raise ValueError("A selected study has no verified source revision.")
            read_history = study.get("read_trial_history")
            if read_history is not None:
                history = read_history()
                if history is not None:
                    facts = {**facts, "historical_campaign": history}
            sources.append({"source_id": source_id, "revision": study["revision"], "facts": facts})
    if len(sources) > 6:
        raise ValueError("Multiple study records match. Please identify the study to consult.")
    return {"owner": owner, "status": "retrieved" if sources else "no_match", "sources": sources}
