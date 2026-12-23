---
{"topic_id":"knowledge-agent","owner":"knowledge","source_refs":["system/knowledge/wiki_memory.md","system/knowledge/publication.md","system/agents/knowledge_agent.md"],"source_revision":{"system/knowledge/wiki_memory.md":"f510dfe2b5d8fd63ad99c17a1e3713c521e91935b9461903c89c456464377981","system/knowledge/publication.md":"5d40b6a58030721fc0017dbcf787c2ab67ec811544a5786ad9518446f6774aa4","system/agents/knowledge_agent.md":"2e341a7162f620cd852f4206daebe8e437e5f9b79eab3e61d3c0473d8d9b08b1"},"verified_at":"2026-12-22T22:33:00+09:00","applicability":"Public AX4LAB reference: knowledge-agent","status":"reviewed"}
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

Open **Sources & verification** to compare the recorded source references and review date. A changed source makes the page **stale**. You can still inspect it in the Wiki. The knowledge context service omits it from new reference packs and direct context reads until the content is reviewed against the current sources.

Reindexing reads the corpus and reports its revision. It leaves the article and its reviewed hashes unchanged. Keep earlier run records and their citations with the evidence available at the time.

## Private memory lifecycle

A memory proposal is a candidate, not an active instruction before confirmation. Edits require revision-aware confirmation; temporary memories have expiry limits. Forget removes stored memory and its private history, not original conversations or experiment artifacts.

Without trusted user identity, the default installation exposes only public Wiki access. A local connection does not authorize private memory.

## Workspace views

Wiki explains the platform; Memory manages permitted memories; Source Library exposes literature. Agent Delivery distinguishes retrieval, delivery and citation. Ontology presents categories and relationships. Sharing a workspace does not imply one unified retrieval pipeline.

Private conversations, raw experiment data and device secrets must not enter public documentation.

Retired Evolution/graph execution records are historical material. Their presence in a store does not require the current Knowledge owner to execute those retired workflows.

[Publication boundary](../publication.md), [Knowledge role](knowledge-role.md), [Wiki and Memory reference](../wiki_memory.md).
