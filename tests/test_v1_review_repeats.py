"""Repeated lines after the 1.0.0b2 review: a statement written over several lines is not cut in two."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bounds  # noqa: E402,F401  every invocation has a deadline

from v1_support import ForestTestCase  # noqa: E402

from memory_forest import checks, move, registry, repeats  # noqa: E402
from memory_forest.config import load_config  # noqa: E402

TODAY = "2051-03-05"
KILN = "04 stm/studio/kiln-two"
SETTINGS = KILN + "/settings.md"


class StructureCase(ForestTestCase):
    def forest(self):
        root = self.copy_synthetic()
        self.assertEqual(self.check(root), [], "the example forest starts clean")
        return root

    def check(self, root) -> list[tuple[str, str, str]]:
        """What ``forest check`` reports: every problem of every check, and the registry's own."""
        _, problems = checks.run_checks(root, load_config(root))
        found = [(item.code, item.path, item.detail) for item in problems]
        found += [(item.code, item.path, item.detail) for item in registry.check(root)]
        return sorted(set(found))

    def text(self, root, path: str) -> str:
        return (root / path).read_text(encoding="utf-8")


class WrappedItems(StructureCase):
    """Two leaves of one subject hold three wrapped list items whose first lines agree and whose ends differ."""

    PROFILE = KILN + "/profile.md"
    FIRST = (
        "- The kiln controller was replaced with a three-zone model by the maker's own technician and",
        "- Juno asked for the thermocouple to be moved to the middle shelf of the kiln, which the maker's",
        "- The firing log of the kiln is kept on paper beside the controller and copied to the studio's",
    )
    IN_PROFILE = ("  it has run without a fault since then.", "  technician did on the same visit.",
                  "  notebook every Friday.")
    IN_SETTINGS = ("  it failed again two weeks later.", "  technician refused to do.", "  spreadsheet by Kiln Bot.")

    def put(self, root, path: str, ends: tuple[str, ...]) -> None:
        page = root / path
        text = page.read_text(encoding="utf-8")
        block = "## Notes\n\n" + "".join(f"{first}\n{end}\n" for first, end in zip(self.FIRST, ends)) + "\n"
        at = text.index("## Timeline") if "## Timeline" in text else text.index("## Links")
        page.write_text(text[:at] + block + text[at:], encoding="utf-8")

    def test_apply_does_not_cut_the_first_line_off_a_wrapped_item_and_leave_its_end(self) -> None:
        root = self.forest()
        self.put(root, self.PROFILE, self.IN_PROFILE)
        self.put(root, SETTINGS, self.IN_SETTINGS)
        self.assertEqual(self.check(root), [])
        waiting = repeats.check(root)["undecided"]
        decisions = [repeats.Decision(item["subject"], item["digest"], self.PROFILE, "the profile is its home")
                     for item in waiting]
        try:
            repeats.execute(root, decisions, today=TODAY)
        except move.MemoryForestError:
            pass  # a refusal that writes nothing is as good
        lines = self.text(root, SETTINGS).splitlines()
        for first, end in zip(self.FIRST, self.IN_SETTINGS):
            if end in lines:
                self.assertEqual(lines[lines.index(end) - 1], first,
                                 f"the end of an item stands without its first line: {end!r}")
            else:
                self.assertIn(end.strip(), self.text(root, self.PROFILE),
                              "what only this leaf said is in neither leaf")

    def test_such_an_apply_is_refused_by_its_code_and_writes_nothing(self) -> None:
        root = self.forest()
        self.put(root, self.PROFILE, self.IN_PROFILE)
        self.put(root, SETTINGS, self.IN_SETTINGS)
        before = self.text(root, SETTINGS)
        decisions = [repeats.Decision(item["subject"], item["digest"], self.PROFILE, "the profile is its home")
                     for item in repeats.check(root)["undecided"]]
        with self.assertRaises(move.MemoryForestError) as refused:
            repeats.execute(root, decisions, today=TODAY)
        self.assertEqual(refused.exception.code, "repeats_removal_unsafe")
        self.assertEqual(self.text(root, SETTINGS), before)

    def test_items_shared_line_for_line_still_leave_the_other_leaf(self) -> None:
        ends = ("  it has run through every firing of the spring and the summer without one fault.",
                "  technician did on the same visit, before the new controller was switched on.",
                "  notebook every Friday by whoever closes the studio that evening.")
        root = self.forest()
        self.put(root, self.PROFILE, ends)
        self.put(root, SETTINGS, ends)
        waiting = repeats.check(root)["undecided"]
        self.assertEqual(len(waiting), 6, "each line of the three items is one the count compares")
        decisions = [repeats.Decision(item["subject"], item["digest"], self.PROFILE, "the profile is its home")
                     for item in waiting]
        repeats.execute(root, decisions, today=TODAY)
        left = self.text(root, SETTINGS)
        for first, end in zip(self.FIRST, ends):
            self.assertNotIn(first, left)
            self.assertNotIn(end, left)
            self.assertIn(first + "\n" + end + "\n", self.text(root, self.PROFILE))
        self.assertEqual(self.check(root), [])


class CutStatements(unittest.TestCase):
    PAGE = (
        "---\nentity: kiln-two\n---\n# Kiln Two\n\n## Notes\n\n"       # lines 1 to 7
        "- one whole item\n"                                              # 8
        "- an item written over two lines,\n  and this is its end\n"      # 9, 10
        "- a parent item\n  - its nested item\n"                          # 11, 12
        "\nA paragraph of two lines,\nthis being the second.\n"           # 13 blank, 14, 15
        "\n```\n- a line kept as written\n  and its next line\n```\n"     # 16 blank, 17 to 20
    )

    def test_a_whole_item_or_every_line_of_a_statement_can_go(self) -> None:
        for numbers in ([8], [9, 10], [11, 12], [12], [14, 15], [8, 9, 10, 11, 12]):
            with self.subTest(numbers=numbers):
                self.assertEqual(repeats.cut_statements(self.PAGE, numbers), [])

    def test_one_line_of_a_statement_written_over_several_cannot_go_alone(self) -> None:
        for numbers in ([9], [10], [14], [15]):
            with self.subTest(numbers=numbers):
                self.assertEqual(len(repeats.cut_statements(self.PAGE, numbers)), 1)

    def test_an_item_does_not_go_and_leave_the_item_nested_under_it(self) -> None:
        self.assertEqual(len(repeats.cut_statements(self.PAGE, [11])), 1)

    def test_lines_of_a_fenced_block_are_no_statement(self) -> None:
        self.assertEqual(repeats.cut_statements(self.PAGE, [18]), [])


if __name__ == "__main__":
    unittest.main()
