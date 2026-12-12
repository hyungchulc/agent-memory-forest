"""The public documents after the 1.0.0b2 review: a link from one page to a heading of another finds it."""

from __future__ import annotations

import re
import sys
import unicodedata
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bounds  # noqa: E402,F401  every invocation has a deadline

DOCS = Path(__file__).resolve().parents[1] / "docs"
FENCE = re.compile(r"(?ms)^```.*?^```\n?")
LINK = re.compile(r"\]\((?P<page>[A-Za-z0-9_.-]+\.md)#(?P<fragment>[^)\s]+)\)")


def anchors(page: Path) -> set[str]:
    """The fragment the repository's site gives each heading of a page."""
    found: set[str] = set()
    for heading in re.findall(r"(?m)^#{1,6}[ \t]+(.+?)[ \t]*$", FENCE.sub("", page.read_text(encoding="utf-8"))):
        text = heading.replace("`", "").replace("*", "").strip().lower()
        found.add("".join(ch for ch in text if ch in "-_ " or unicodedata.category(ch)[0] in "LN").replace(" ", "-"))
    return found


class HeadingLinkTests(unittest.TestCase):
    def test_a_link_from_the_tools_page_to_the_design_page_names_a_heading_it_has(self) -> None:
        tools = (DOCS / "tools.md").read_text(encoding="utf-8")
        targets = sorted({found["fragment"] for found in LINK.finditer(tools) if found["page"] == "v1-design.md"})
        self.assertIn("12-settings-foresttoml", targets)
        there = anchors(DOCS / "v1-design.md")
        for target in targets:
            with self.subTest(target=target):
                self.assertIn(target, there)


if __name__ == "__main__":
    unittest.main()
