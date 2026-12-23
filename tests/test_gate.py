import unittest

from yoke.gate import needs_approval
from yoke.models import Risk, ToolManifest
from yoke.registry import Registry
from yoke.db import Store
import tempfile
from pathlib import Path


def manifest(name: str, risk: Risk) -> ToolManifest:
    return ToolManifest(name=name, description="", parameters={"type": "object", "properties": {}}, risk=risk)


class GateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.registry = Registry(Store(Path(self.temp.name) / "yoke.db"))
        self.read = self.registry.get("read")
        self.search = self.registry.get("search")
        self.write = self.registry.get("write")
        self.bash = self.registry.get("bash")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_manual_always_asks(self) -> None:
        self.assertTrue(needs_approval("manual", self.read))
        self.assertTrue(needs_approval("manual", self.bash))

    def test_automatic_preapproves_read_and_write_risk(self) -> None:
        self.assertFalse(needs_approval("automatic", self.read))
        self.assertFalse(needs_approval("automatic", self.search))
        self.assertFalse(needs_approval("automatic", self.write))
        self.assertFalse(needs_approval("automatic", manifest("any", Risk.WRITE)))

    def test_automatic_asks_for_exec_and_net(self) -> None:
        self.assertTrue(needs_approval("automatic", self.bash))
        self.assertTrue(needs_approval("automatic", manifest("net", Risk.NET)))

    def test_bash_governed_by_risk_not_name(self) -> None:
        # si bash cambia a risk READ en sqlite/comportamiento, no pide
        bash_read = manifest("bash", Risk.READ)
        self.assertFalse(needs_approval("automatic", bash_read))


if __name__ == "__main__":
    unittest.main()
