"""A subject has one rule list, and a read of any of its leaves shows that list whole (contract, section 5)."""

from __future__ import annotations

import sys
from pathlib import Path

import bounds  # installs a deadline for every unittest invocation

sys.path.insert(0, str(Path(__file__).resolve().parent))

from v1_support import ForestTestCase  # noqa: E402

from memory_forest import search  # noqa: E402

KILN = "03 mtm/studio/kiln-two.md"
REPAIRS = "04 stm/studio/kiln-two/repairs.md"


class RuleListTests(ForestTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = self.copy_synthetic()

    def rules(self, spec: str, reader: str, **options: object) -> dict[str, list[tuple[str, str]]]:
        """What came after the page asked for: each page, with the heading and text of its sections."""
        first, *rest = search.read(self.root, spec, reader=reader, **options)["results"]
        self.assertEqual((first["path"], first["why"]), (spec.partition("#")[0], ["read"]))
        for page in rest:
            self.assertEqual({tuple(section["why"]) for section in page["sections"]} | {tuple(page["why"])}, {("rules",)})
        return {page["path"]: [(section["heading"], section["text"]) for section in page["sections"]] for page in rest}

    def test_every_read_of_a_leaf_shows_the_whole_list_of_its_board(self) -> None:
        board = self.root / KILN
        text = board.read_text(encoding="utf-8")
        added = "- Bisque loads cool below 90 °C before the lid opens; Juno's rule of 2042-04-02"
        board.write_text(text.replace("## Rules\n\n", f"## Rules\n\n{added}\n"), encoding="utf-8")
        whole = board.read_text(encoding="utf-8").split("## Rules\n", 1)[1].split("\n## ", 1)[0]
        for spec, options in ((REPAIRS, {}), (f"{REPAIRS}#timeline", {}), (REPAIRS, {"lines": (1, 2)})):
            with self.subTest(spec=spec, **options):
                found = self.rules(spec, "kiln-bot", **options)
                # The studio's tree page holds patterns of an area, not rules of this subject.
                self.assertEqual(list(found), [KILN])
                self.assertEqual([heading for heading, _text in found[KILN]], ["Rules"])
                self.assertEqual(found[KILN][0][1].split(), ["##", "Rules", *whole.split()])

    def test_a_leaf_of_an_agents_own_tree_comes_with_its_instructions_and_lessons(self) -> None:
        page = "02 ltm/kiln-bot_LTM.md"
        found = self.rules("04 stm/kiln-bot/methods/cooling-curves.md", "kiln-bot")
        self.assertEqual({path: [heading for heading, _text in sections] for path, sections in found.items()},
                         {page: ["Standing instructions", "Lessons"]})
        self.assertIn("never above it", found[page][0][1])

    def test_a_page_with_no_rules_to_show_comes_alone(self) -> None:
        for spec in ("04 stm/people/acquaintances/odile-brask.md", KILN, "05 daily/2042-05-14.md"):
            with self.subTest(spec=spec):
                self.assertEqual(self.rules(spec, "studio-hub"), {})
        # A board that is not there is the structure check's to name; the leaf is read all the same.
        (self.root / KILN).unlink()
        self.assertEqual(self.rules(REPAIRS, "studio-hub"), {})


if __name__ == "__main__":
    import unittest

    unittest.main()
