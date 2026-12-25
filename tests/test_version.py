"""The version shown in the docs must match the VERSION file."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class Version(unittest.TestCase):
    def test_docs_match_version_file(self):
        version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        self.assertRegex(version, r"^\d+\.\d+(\.\d+)?$")
        number = r"(\d+(?:\.\d+)+)"
        date = r"(\d{4}-\d{2}-\d{2})"
        shown = {
            "README version line": ("README.md", rf"^### Current version: v{number}\s*$"),
            "README badge": ("README.md", rf"badge/version-v{number}-"),
            "PLAYBOOK version line": ("PLAYBOOK.md", rf"^Version {number},"),
            "newest CHANGELOG entry": ("CHANGELOG.md", rf"^## v{number} "),
        }
        for place, (name, pattern) in shown.items():
            with self.subTest(place):
                m = re.search(pattern, (ROOT / name).read_text(encoding="utf-8"), re.M)
                self.assertIsNotNone(m, f"no version found in {name}")
                self.assertEqual(m.group(1), version)

        released = re.search(rf"^Released {date}", (ROOT / "README.md").read_text(encoding="utf-8"), re.M)
        newest = re.search(rf"^## v{number} \({date}\)", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M)
        self.assertIsNotNone(released, "no release date in README.md")
        self.assertIsNotNone(newest, "no dated entry in CHANGELOG.md")
        self.assertEqual(released.group(1), newest.group(2))


if __name__ == "__main__":
    unittest.main()
