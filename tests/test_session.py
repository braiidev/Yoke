import tempfile
import unittest
from pathlib import Path

from repl_operador.session import Session


class SessionTest(unittest.TestCase):
    def test_save_and_load(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "s.json"
            session = Session.new(temp, mode="automatic", model="demo")
            session.log("user_message", text="hola")
            session.messages.append({"role": "user", "content": "hola"})
            session.save(path)

            loaded = Session.load(path)
            self.assertEqual(loaded.id, session.id)
            self.assertEqual(loaded.mode, "automatic")
            self.assertEqual(loaded.model, "demo")
            self.assertEqual(len(loaded.events), 1)
            self.assertEqual(loaded.events[0].type, "user_message")
            self.assertEqual(loaded.messages[0]["content"], "hola")


if __name__ == "__main__":
    unittest.main()
