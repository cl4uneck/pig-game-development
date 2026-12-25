"""The offline importer must preserve the original validation boundaries."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from backlog import card_validation as cards


def card(key, **overrides):
    fields = dict(id=key, title=key, type="task", milestone="M1a", track="A",
                  repo="development", source="production/roadmap/parallel-plan.md",
                  depends_on=[], files=["sim/module/**"], unity_editor=False,
                  role="gameplay-programmer", size="M", priority=2, goal="Verify",
                  acceptance=["Test passes"], evidence=["Log"])
    fields.update(overrides)
    return fields


class CardValidation(unittest.TestCase):
    def test_dependency_order_and_external_ids(self):
        rows = [card("B", depends_on=["A"]), card("A", depends_on=["external"])]
        self.assertFalse(cards.validate_seed(rows)["ok"])
        self.assertTrue(cards.validate_seed(rows, known_ids={"external"})["ok"])
        self.assertEqual([item["id"] for item in cards.topo_order(rows)], ["A", "B"])

    def test_invalid_graph_and_ambiguous_inputs(self):
        for rows in ([card("A"), card("A")],
                     [card("A", depends_on=["B"]), card("B", depends_on=["A"])],
                     [card("A", deps=["B"])], [card("A", priority=True)],
                     [card("A", acceptance=[])], [card("A", type="human")]):
            with self.subTest(rows=rows):
                self.assertFalse(cards.validate_seed(rows)["ok"])

    def test_oversized_file_scope_is_never_accepted(self):
        for scope in ("**", "game/**", "sim/**", "./tools/**", "assets\\**", "docs/**/*"):
            with self.subTest(scope=scope):
                self.assertFalse(cards.validate_seed([card("A", files=[scope])])["ok"])


if __name__ == "__main__":
    unittest.main()
