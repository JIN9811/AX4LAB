---
{"topic_id":"knowledge-agent","owner":"knowledge","source_refs":["system/knowledge/wiki_memory.md","system/knowledge/publication.md","system/agents/knowledge_agent.md"],"source_revision":{"system/knowledge/wiki_memory.md":"da12ded5a60dd545948fd689fa52cc8c2ba8d0940351c9d402883eccbf376c20","system/knowledge/publication.md":"f01c50dce937f5cc510570b0cef877ba6a92958bf207669b1909414810127e81","system/agents/knowledge_agent.md":"15893fa45a36d0d25c495015ce20a9f7f4fa6b349580f30e4bfa7d64d9347739"},"verified_at":"2026-12-16T00:00:00+09:00","applicability":"Public AX4LAB reference: knowledge-agent","status":"reviewed"}
---

# Knowledge Stores — Wiki, Memory and Source Library

Platform explanations, private context, literature and experimental results have different ownership, privacy and lifecycles. They are not a single chat-history store.

| Store | Contents | Reading criteria |
|---|---|---|
| AX4LAB Wiki | Reviewed platform explanations | Source hashes and freshness |
| Private Memory | Confirmed preferences, research context and decisions | Trusted identity and permitted scope |
| Source Library | Original literature and curated material | Source, page and block citations |
| Execution Knowledge | Run/loop observations and interpretations | Specimen, run and evidence identity |

## Chat memory on this browser

Open Chat → Memory on localhost. The local model and each secure API destination have separate preferences. Enabling API memory requires explicit consent to send that destination’s confirmed preferences with text questions. Switching off stops recall and saving without deleting entries. Use Forget to remove one. The browser profile grants no access to ORC, System, operational agents or the Knowledge Workspace. Public Wiki search works independently of this switch.

## Wiki sources

The Wiki is a reviewed guide, not an automatic copy of every document. Source references and SHA-256 revisions determine fresh/stale status. Changed sources require content review; updating hashes alone is not review.

## Private memory lifecycle

A memory proposal is a candidate, not an active instruction before confirmation. Edits require revision-aware confirmation; temporary memories have expiry limits. Forget removes stored memory and its private history, not original conversations or experiment artifacts.

Without trusted user identity, the default installation exposes only public Wiki access. A local connection does not authorize private memory.

## Workspace views

Wiki explains the platform; Memory manages permitted memories; Source Library exposes literature. Agent Delivery distinguishes retrieval, delivery and citation. Ontology presents categories and relationships. Sharing a workspace does not imply one unified retrieval pipeline.

Private conversations, raw experiment data and device secrets must not enter public documentation.

Retired Evolution/graph execution records are historical material. Their presence in a store does not require the current Knowledge owner to execute those retired workflows.

[Publication boundary](../publication.md), [Knowledge role](knowledge-role.md), [Wiki and Memory reference](../wiki_memory.md).
