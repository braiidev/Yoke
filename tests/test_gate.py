import unittest

from repl_operador.gate import DEFAULT_PREAPPROVED, needs_approval
from repl_operador.registry import Registry


class GateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = Registry()
        self.read = self.registry.get("read")
        self.search = self.registry.get("search")
        self.write = self.registry.get("write")

    def test_manual_ai_always_asks(self) -> None:
        self.assertTrue(
            needs_approval("manual", DEFAULT_PREAPPROVED, self.read)
        )

    def test_automatic_preapproved_does_not_ask(self) -> None:
        self.assertFalse(
            needs_approval("automatic", DEFAULT_PREAPPROVED, self.read)
        )
        self.assertFalse(
            needs_approval("automatic", DEFAULT_PREAPPROVED, self.search)
        )

    def test_automatic_not_preapproved_asks(self) -> None:
        self.assertTrue(
            needs_approval("automatic", DEFAULT_PREAPPROVED, self.write)
        )


if __name__ == "__main__":
    unittest.main()
