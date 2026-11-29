"""Read-only references into the existing scoped Live transcript."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from typing import TYPE_CHECKING

from fastapi import HTTPException

from app import session_context, session_context_window
from knowledge.credential_guard import admit_credential_free_text


if TYPE_CHECKING:
    from app.controller import MainController


def document_span(answer: str, extracted: str, quote, file_hash: str) -> dict | None:
    if quote is None or quote == "":
        return None
    if (not isinstance(quote, str) or not quote.strip() or len(quote) > 400
            or quote not in extracted or quote not in answer):
        raise ValueError("Unverified document quotation")
    # Only an offset into the already visible answer is stored. The file text is discarded.
    return {"start": answer.index(quote), "length": len(quote),
            "source_sha256": hashlib.sha256((file_hash + quote).encode()).hexdigest(),
            "answer_sha256": hashlib.sha256(answer.encode()).hexdigest()}


def recent_origins(controller, session_id, *, first=None):
    if not session_id or session_id != controller._planning_session_id:
        return []
    rows = session_context_window.reusable_rows(controller, controller._planning_messages[-12:], first=first)
    origins = []
    for index in range(len(rows) - 1, 0, -1):
        row, operator = rows[index], rows[index - 1]
        attachment, scope = row.get("attachment"), row.get("attachment_scope")
        if (row.get("role") != "orchestrator" or row.get("ok") is not True or not attachment
                or not isinstance(scope, dict) or scope.get("session_id") != session_id or scope.get("run_id") != controller._state.run_id
                or operator.get("role") != "operator" or operator.get("attachment") != attachment
                or operator.get("attachment_scope") != scope or not row.get("message_id")):
            continue
        origins.append(row)
        if len(origins) == 2:
            break
    return origins


def _source(row):
    meta = row["attachment"]
    answer = row.get("content")
    if (not isinstance(meta, dict) or not isinstance(answer, str) or not answer.strip()
            or not isinstance(meta.get("filename"), str) or not isinstance(meta.get("mime_type"), str)
            or not isinstance(meta.get("sha256"), str) or len(meta["sha256"]) != 64):
        raise HTTPException(409, "The earlier attachment record is incomplete. Reattach the file.")
    span = row.get("document_span")
    kind = "previous_image_answer" if meta["mime_type"].startswith("image/") else "previous_document_answer"
    text = answer[:800]
    if span:
        if not isinstance(span, dict):
            raise HTTPException(409, "The earlier quotation is incomplete.")
        start, length = span.get("start"), span.get("length")
        if (type(start) is not int or type(length) is not int or start < 0 or not 0 < length <= 400
                or start + length > len(answer) or span.get("answer_sha256") != hashlib.sha256(answer.encode()).hexdigest()):
            raise HTTPException(409, "The earlier evidence record changed. Reattach the file.")
        text = answer[start:start + length]
        if span.get("source_sha256") != hashlib.sha256((meta["sha256"] + text).encode()).hexdigest():
            raise HTTPException(409, "The document quotation cannot be verified. Reattach the file.")
        kind = "verified_document_quote"
    try:
        admit_credential_free_text(text)
    except ValueError:
        raise HTTPException(409, "The prior answer is unavailable for recall.") from None
    return {"source_id": row["message_id"], "filename": meta["filename"], "attachment_sha256": meta["sha256"],
            "kind": kind, "text": text}


@dataclass(frozen=True)
class EvidenceRecall:
    controller: MainController
    scope: dict
    sources: list[dict]
    revision: int

    @classmethod
    def open(cls, controller, session_id):
        scope = session_context.local_scope(controller, session_id, controller._state.run_id)
        policy = session_context.read(controller)
        origins = recent_origins(controller, session_id)
        if not origins or origins[0]["attachment_scope"] != scope:
            raise HTTPException(409, "No matching recent attachment in this session and destination. Reattach it.")
        sources = [_source(row) for row in origins if row["attachment_scope"] == scope
                   and session_context.eligibility(row, policy["excluded"]) == "available"]
        if not sources:
            raise HTTPException(409, "No prior attachment is available for reuse in this session.")
        if len({s["source_id"] for s in sources}) != len(sources):
            raise HTTPException(409, "The earlier evidence records are ambiguous.")
        return cls(controller, scope, sources, policy["revision"])

    def check(self):
        current = self.open(self.controller, self.scope["session_id"])
        if self.revision != current.revision or self.scope != current.scope or self.sources != current.sources:
            raise HTTPException(409, "The selected transcript evidence changed. Review the current conversation.")
        return self.scope

    def receipt(self, citations):
        if not isinstance(citations, list) or len(citations) > len(self.sources):
            raise ValueError("Invalid transcript citations")
        records = {s["source_id"]: s for s in self.sources}
        cited = []
        spans = []
        for item in citations:
            if not isinstance(item, dict) or set(item) != {"source_id", "quote"}:
                raise ValueError("Invalid transcript citation")
            source_id, quote = item["source_id"], item["quote"]
            if (not isinstance(source_id, str) or source_id not in records or source_id in cited
                    or not isinstance(quote, str) or not quote.strip() or quote not in records[source_id]["text"]):
                raise ValueError("Citation does not match delivered evidence")
            cited.append(source_id)
            spans.append({"source_id": source_id, "start": records[source_id]["text"].index(quote), "length": len(quote)})
        return {"retrieved_ids": list(records), "delivered_ids": list(records), "cited_ids": cited, "citation_spans": spans,
                "sources": [{k: s[k] for k in ("source_id", "kind", "filename", "attachment_sha256")} for s in self.sources]}

    def answer_note(self, receipt):
        cited = [s for s in self.sources if s["source_id"] in receipt["cited_ids"]]
        labels = {"previous_image_answer": "earlier image answer", "previous_document_answer": "earlier document answer",
                  "verified_document_quote": "quotation checked against the uploaded document"}
        return "Earlier evidence from " + ", ".join(f"{s['filename']} ({labels[s['kind']]})" for s in cited) + ". Original files were not reopened."
