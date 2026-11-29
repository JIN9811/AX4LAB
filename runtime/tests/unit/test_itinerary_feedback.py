from copy import deepcopy
import unittest

from agents.core.orchestrator.itinerary_feedback import itinerary_feedback


def packet(stages, edges):
    return {"previous": {
        "steps": [{"stage": s, "purpose": "planned visit"} for s in stages],
        "graph_edit": {"actions": [{"op": "connect", "source": a, "target": b} for a, b in edges]},
    }}


def route(source, *targets):
    return {"op": "outbound", "source": source, "routes": [{"target": stage} for stage in targets]}


def visits(*items):
    return {"op": "itinerary", "steps": list(items)}


class ItineraryFeedbackTest(unittest.TestCase):
    def setUp(self):
        self.scope = packet(["inspect", "sample", "record"], [("inspect", "sample"), ("sample", "record")])

    def evaluate(self, *edits):
        return itinerary_feedback(self.scope, {"kind": "revise", "changes": list(edits)})

    def test_missing_immediate_edge_even_with_transitive_path(self):
        findings = self.evaluate(visits(0, 2))
        self.assertEqual([(x["code"], x["path"]) for x in findings], [
            ("missing_itinerary_connection", "/changes/0/steps/1")
        ])
        self.assertIn("inspect", findings[0]["message"])
        self.assertIn("record", findings[0]["message"])

    def test_authored_outbound_replaces_previous_targets_and_is_order_independent(self):
        itinerary = visits(0, {"stage": "record", "purpose": "direct reading"})
        replacement = route("inspect", "record")
        before = deepcopy((self.scope, itinerary, replacement))
        self.assertEqual(self.evaluate(itinerary, replacement), [])
        self.assertEqual(self.evaluate(replacement, itinerary), [])
        self.assertEqual((self.scope, itinerary, replacement), before)
        missing = self.evaluate(replacement)
        self.assertEqual([r["path"] for r in missing], ["/previous/steps/1"])

    def test_conflicting_source_can_only_report_absence_across_every_interpretation(self):
        a, b = route("inspect", "sample"), route("inspect", "archive")
        uncertain = self.evaluate(a, b, visits(0, 2))
        self.assertEqual([(r["code"], r["path"]) for r in uncertain],
                         [("ambiguous_itinerary_connection", "/changes/2/steps/1")])
        self.assertEqual(self.evaluate(b, route("inspect", "record"), visits(0, 1)), [])
        self.assertEqual(self.evaluate(a, route("inspect", "record"), visits(0, 2)), [])

    def test_malformed_or_unknown_source_does_not_create_absence_evidence(self):
        self.assertEqual(self.evaluate({"op": "outbound", "source": "inspect", "routes": [None]}, visits(0, 2)), [])
        self.assertEqual(self.evaluate({"op": "outbound", "source": [], "routes": []}, visits(0, 2)), [])
        self.assertEqual(self.evaluate(visits(0, 2), visits(0, 1)), [])

    def test_unresolved_index_does_not_bridge_its_neighbors(self):
        for reference in (9, -1, True, {}, {"stage": []}):
            with self.subTest(reference=reference):
                findings = self.evaluate(visits(0, reference, 2))
                self.assertEqual([(r["code"], r["path"]) for r in findings],
                                 [("unresolved_itinerary_step", "/changes/0/steps/1")])

    def test_explicit_repeat_requires_authored_self_edge(self):
        repeat = visits(0, {"stage": "inspect", "purpose": "repeat observation"}, 1)
        self.assertEqual(len(self.evaluate(repeat)), 1)
        self.assertEqual(self.evaluate(route("inspect", "inspect", "sample"), repeat), [])

    def test_empty_replacement_removes_edges_and_duplicate_old_index_is_unresolved(self):
        missing = self.evaluate(route("inspect"))
        self.assertEqual([r["path"] for r in missing], ["/previous/steps/1"])
        invalid = self.evaluate(visits(0, 0, 1))
        self.assertEqual([(r["code"], r["path"]) for r in invalid],
                         [("unresolved_itinerary_step", "/changes/0/steps/1")])

    def test_no_findings_for_unrelated_edit_or_missing_scope(self):
        self.assertEqual(self.evaluate({"op": "summary", "text": "Read the sample."}), [])
        self.assertEqual(itinerary_feedback({}, {"kind": "revise", "changes": [visits(0, 1)]}), [])
