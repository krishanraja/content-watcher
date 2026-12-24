"""On GitHub every test runs. A test skipped for a missing tool passes without testing anything.

Until 24 December 2026 the pull request job had no speech maker and no Pillow, so the spoken-words test and the PDF
test were skipped on every run and the job was still green. Use a skip decorator, never skipTest inside a test: this
reads the decorators.
"""

import os
import sys
import unittest
from pathlib import Path

ON_GITHUB_LINUX = bool(os.environ.get("GITHUB_ACTIONS")) and sys.platform == "linux"
ALLOWED = {"a real window can only be looked for on Windows"}  # windows.yml runs it


def every_test(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from every_test(item)
        else:
            yield item


def skipped(tests) -> dict[str, str]:
    """Each test a decorator would skip here, and the reason it gives."""
    out = {}
    for test in tests:
        method = getattr(test, getattr(test, "_testMethodName", ""), None)
        for holder in (type(test), method):
            if getattr(holder, "__unittest_skip__", False):
                out[test.id()] = getattr(holder, "__unittest_skip_why__", "")
    return out


class NothingSkippedTests(unittest.TestCase):
    @unittest.skipUnless(ON_GITHUB_LINUX, "only GitHub's Linux job must have every tool")
    def test_no_test_is_skipped_for_a_missing_tool(self):
        tests = list(every_test(unittest.TestLoader().discover(str(Path(__file__).parent))))
        self.assertGreater(len(tests), 200)
        missing = {name: why for name, why in skipped(tests).items() if why not in ALLOWED}
        self.assertEqual(missing, {}, "add the missing tool to the tests job in .github/workflows/checks.yml")

    def test_a_skipped_test_is_seen(self):
        class Sample(unittest.TestCase):
            @unittest.skip("no tool")
            def test_one(self): ...

            def test_two(self): ...

        @unittest.skip("no tool at all")
        class Whole(unittest.TestCase):
            def test_three(self): ...

        found = skipped([Sample("test_one"), Sample("test_two"), Whole("test_three")])
        self.assertEqual(sorted(found.values()), ["no tool", "no tool at all"])


if __name__ == "__main__":
    unittest.main()
