"""Code ported from another project keeps that project's licence: its notice in the file, its name in
THIRD_PARTY_NOTICES.md, and the licence's full text in the repository and in every built package."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOTICES = ROOT / "THIRD_PARTY_NOTICES.md"
APACHE = ROOT / "LICENSES" / "Apache-2.0.txt"


def ported_files() -> list[Path]:
    """Every source file that says it was ported from HyperFrames."""
    return sorted(path for path in (ROOT / "content_watcher").rglob("*.py")
                  if "Ported to Python from HyperFrames" in path.read_text(encoding="utf-8"))


class PortedCodeKeepsItsLicenceTests(unittest.TestCase):
    def test_the_full_apache_licence_text_is_in_the_repository(self):
        text = APACHE.read_text(encoding="utf-8")
        self.assertIn("Apache License", text.splitlines()[0])
        self.assertIn("Version 2.0, January 2004", text)
        for section in ("1. Definitions.", "4. Redistribution.", "7. Disclaimer of Warranty.",
                        "9. Accepting Warranty or Additional Liability.", "END OF TERMS AND CONDITIONS"):
            self.assertIn(section, text)
        self.assertGreater(len(text), 10_000)

    def test_six_files_are_ported_and_each_carries_the_notice_and_points_at_the_text(self):
        files = ported_files()
        self.assertEqual([path.name for path in files],
                         ["cutfinder.py", "events.py", "look.py", "match.py", "rhythm.py", "setups.py"])
        for path in files:
            head = " ".join(path.read_text(encoding="utf-8")[:2500].split())
            for needed in ("Copyright 2026 HeyGen, Inc.", "Licensed under the Apache License, Version 2.0",
                           "at commit 199c12c", "Changes from the original:", "LICENSES/Apache-2.0.txt",
                           "THIRD_PARTY_NOTICES.md"):
                self.assertIn(needed, head, f"{path.name} lacks {needed!r}")

    def test_the_notices_page_names_every_ported_file_and_the_commit(self):
        text = NOTICES.read_text(encoding="utf-8")
        self.assertIn("199c12c743425dcdbef7feecef6284c3b3998b9e", text)
        self.assertIn("Copyright 2026 HeyGen, Inc.", text)
        self.assertIn("LICENSES/Apache-2.0.txt", text)
        for path in ported_files():
            self.assertIn(f"`{path.relative_to(ROOT).as_posix()}`", text)

    def test_the_package_says_both_licences_and_ships_both_texts(self):
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertRegex(text, r'(?m)^license = "MIT AND Apache-2\.0"$')
        listed = re.search(r"(?m)^license-files = \[(.*)\]$", text)
        self.assertIsNotNone(listed)
        for name in ("LICENSE", "LICENSES/Apache-2.0.txt", "THIRD_PARTY_NOTICES.md"):
            self.assertIn(f'"{name}"', listed.group(1))
            self.assertTrue((ROOT / name).is_file(), name)
        self.assertIn("MIT License", (ROOT / "LICENSE").read_text(encoding="utf-8"))

    def test_the_readme_says_where_the_licence_is(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("THIRD_PARTY_NOTICES.md", text)
        self.assertIn("LICENSES/Apache-2.0.txt", text)


if __name__ == "__main__":
    unittest.main()
