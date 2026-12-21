"""Check the standalone retry controller without importing the live plugin."""
from pathlib import Path
import runpy
import unittest

Counter = runpy.run_path(str(Path(__file__).parent / "plugins/wrenext/stuck.py"))["Counter"]


class RetryTests(unittest.TestCase):
    def test_repeat_is_scoped_to_conversation(self):
        counter = Counter()
        for expected in (None, None, "retry"):
            self.assertEqual(counter.after("one", "inspect", {}, "unchanged", False), expected)
        self.assertIsNone(counter.after("two", "inspect", {}, "unchanged", False))

    def test_refusals_do_not_trigger_takeover(self):
        counter = Counter()
        for _ in range(10):
            self.assertIsNone(counter.after("one", "inspect", {}, "Permission denied", True))


if __name__ == "__main__":
    unittest.main()
