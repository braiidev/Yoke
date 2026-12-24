import tempfile
import unittest
from pathlib import Path

from evals.discover_eval import CASES, SELECTOR_CASES, build_registry, recall_at_k
from yoke.db import Store
from yoke.registry import Registry


class EvalFixtureTest(unittest.TestCase):
    def test_catalogs_are_isolated_and_cases_labeled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            small = Registry(Store(Path(tmp) / "small.db"))
            large = build_registry(Store(Path(tmp) / "large.db"))
            small_names = {m.name for m in small.active()}
            large_names = {m.name for m in large.active()}
            self.assertEqual(len(small_names), 6)
            self.assertEqual(len(large_names), 14)
            for case in CASES:
                self.assertIn(case.kind, ("tool", "chat", "unsupported"))
                if case.kind == "tool":
                    self.assertIn(case.tool, large_names)
            for size, case in SELECTOR_CASES:
                self.assertIn(size, ("small", "large"))
                self.assertIn(case, CASES)
                if case.kind == "tool" and size == "small":
                    self.assertIn(case.tool, small_names)

    def test_recall_at_k_uses_only_tool_cases_and_discover(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            registry = Registry(Store(Path(tmp) / "small.db"))
            cases = (
                CASES[0],  # list
                CASES[2],  # read
                CASES[12],  # chat (no cuenta)
            )
            self.assertEqual(recall_at_k(registry, cases, 1), 0.5)
            self.assertEqual(recall_at_k(registry, cases, 2), 1.0)
            self.assertEqual(recall_at_k(registry, cases, 3), 1.0)
