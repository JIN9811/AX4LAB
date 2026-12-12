---
{"topic_id":"knowledge-role","owner":"knowledge_agent","source_refs":["system/agents/knowledge_agent.md","system/knowledge/wiki_memory.md"],"source_revision":{"system/agents/knowledge_agent.md":"15893fa45a36d0d25c495015ce20a9f7f4fa6b349580f30e4bfa7d64d9347739","system/knowledge/wiki_memory.md":"d295406dcd5e3e6152855faca5eece2fce11ceb36d805a3a1a09922a00ef7f1a"},"verified_at":"2026-12-13T00:00:00+09:00","applicability":"Public AX4LAB reference: knowledge-role","status":"reviewed"}
---

# Knowledge Agent — Source-Backed Context

## Runtime decision reference

Knowledge curates sources under the supplied scope and records their provenance and applicability. Platform documentation explains roles; it does not establish current measurements, completion, approval or safety. Keep historical observations, hypotheses and current owner evidence distinct.

## Overview

Knowledge (KNW) inspects, searches, reads and curates experimental evidence, literature and records for other agents. It does not replace Analysis calculations or BO selection, authorize device work or approve settings.

## How a source becomes useful

Start with the source and the question it can answer. A manual can describe a file format; a run-bound measurement is needed to establish the recorded value. Keep the source identifier and scope with each claim. A retrieved excerpt is not proof that a model used it, and an experiment note is not automatically a general operating rule.

## Work within an experiment

1. Inspect evidence bound to the current run and loop.
2. Search permitted records and read the required sources.
3. Separate observations, interpretations and hypotheses.
4. Save source-linked notes when needed.
5. Deliver grounded context or explain the evidence gap.

Seeing a search-result ID does not mean the source was read. A successful note receipt can support rereading that new record within the same scope; it does not authorize arbitrary IDs.

## Separate stores

Public Wiki describes the platform. Private Memory holds confirmed personal preferences and research context under trusted identity. Source Library preserves literature and provenance. Execution knowledge holds run-specific measurements and decisions. These are not interchangeable memories, and conversations are not automatically published.

## Retrieved, delivered and used

Retrieved means found by search. Delivered means included in a model request. Used requires valid citation evidence referencing supplied records. Missing citations can mean Unknown, not necessarily deliberate exclusion.

Configured owner plans apply supported scopes, sources and budgets to future runs. They do not alter current experiment evidence or broaden private access.

The active Knowledge owner does not generate Evolution proposals or activate variants. Retired records remain historical reference, not additional tasks required to complete a cycle.

[Knowledge reference](../../agents/knowledge_agent.md), [knowledge stores](knowledge-agent.md), [Wiki and Memory contracts](../wiki_memory.md).
