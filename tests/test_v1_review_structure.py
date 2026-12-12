"""Structure and moves after the 1.0.0b2 review: moves that left a forest `forest check` or the lint rejects.

Every test works on the repository's own example forest (``examples/synthetic-forest``), which the check
and the lint call clean before the move.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bounds  # noqa: E402,F401  every invocation has a deadline

from v1_support import ForestTestCase  # noqa: E402

from memory_forest import checks, lint, move, registry  # noqa: E402
from memory_forest.config import load_config  # noqa: E402
from memory_forest.model import parse_page  # noqa: E402

TODAY = "2051-03-05"
KILN = "04 stm/studio/kiln-two"
REPAIRS = KILN + "/repairs.md"
SETTINGS = KILN + "/settings.md"
CINDERWELL = "04 stm/admin/shops/cinderwell-supply.md"


class StructureCase(ForestTestCase):
    def forest(self):
        root = self.copy_synthetic()
        self.assertEqual(self.check(root), [], "the example forest starts clean")
        self.assertEqual(self.violations(root), [], "the example forest starts with no lint violation")
        return root

    def check(self, root) -> list[tuple[str, str, str]]:
        """What ``forest check`` reports: every problem of every check, and the registry's own."""
        _, problems = checks.run_checks(root, load_config(root))
        found = [(item.code, item.path, item.detail) for item in problems]
        found += [(item.code, item.path, item.detail) for item in registry.check(root)]
        return sorted(set(found))

    def violations(self, root) -> list[tuple[str, str, str]]:
        report = lint.lint(root)
        return sorted({(hit.code, hit.path, hit.message) for hit in report.hits if hit.class_ == lint.VIOLATION})

    def text(self, root, path: str) -> str:
        return (root / path).read_text(encoding="utf-8")


class PromoteToTree(StructureCase):
    def test_promoting_a_branch_to_a_tree_leaves_forest_check_clean(self) -> None:
        root = self.forest()
        move.execute(root, "promote", subject="kiln-two", today=TODAY)
        self.assertEqual(self.check(root), [])

    def test_a_tree_page_holds_no_pointers_section_after_a_promotion(self) -> None:
        root = self.forest()
        move.execute(root, "promote", subject="kiln-two", today=TODAY)
        for page in ("02 ltm/studio_LTM.md", "02 ltm/kiln-two_LTM.md"):
            self.assertNotIn("## Pointers", self.text(root, page), page)

    def test_the_new_trees_root_line_is_not_cut_in_the_middle_of_a_sentence(self) -> None:
        root = self.forest()
        move.execute(root, "promote", subject="kiln-two", today=TODAY)
        line = next(line for line in self.text(root, "01 xltm/XLTM.md").splitlines() if line.startswith("- `kiln-two`"))
        self.assertFalse(line.endswith("watches its"), line)
        self.assertRegex(line, r"[.!?…]$|2039$")

    def test_a_pointer_the_board_held_by_hand_stays_as_a_record_line_of_the_new_tree_page(self) -> None:
        root = self.forest()
        board = root / "03 mtm/studio/kiln-two.md"
        text = board.read_text(encoding="utf-8")
        by_hand = "- `03 mtm/admin/shops.md` — where the kiln's suppliers are kept\n"
        head, rest = text.split("## Pointers\n", 1)
        board.write_text(head + "## Pointers\n\n" + by_hand + rest.lstrip("\n"), encoding="utf-8")
        self.assertEqual(self.check(root), [], "a pointer to a board is the board's own, written by hand")
        move.execute(root, "promote", subject="kiln-two", today=TODAY)
        self.assertEqual(self.check(root), [])
        page = self.text(root, "02 ltm/kiln-two_LTM.md")
        self.assertNotIn("## Pointers", page)
        self.assertIn("`03 mtm/admin/shops.md`", page.split("## Update record", 1)[1])


class Merge(StructureCase):
    def test_a_merged_in_leaf_does_not_name_its_own_subject_in_about(self) -> None:
        root = self.forest()
        self.assertIn("about: kiln-two\n", self.text(root, CINDERWELL))
        move.execute(root, "merge", keep="kiln-two", drop="cinderwell-supply", today=TODAY)
        moved = self.text(root, KILN + "/orders.md")
        self.assertIn("entity: kiln-two\n", moved)
        self.assertNotIn("about: kiln-two\n", moved)

    def test_a_merge_leaves_no_lint_violation(self) -> None:
        root = self.forest()
        move.execute(root, "merge", keep="kiln-two", drop="cinderwell-supply", today=TODAY)
        self.assertEqual(self.violations(root), [])


class Parsing(StructureCase):
    FENCE = "How Juno wrote the fix down:\n\n```\n~~~\n## Steps\n```\n\n"
    LONG_FENCE = "How Juno wrote the fix down:\n\n````\n```\n## Steps\n```\n````\n\n"

    def with_block(self, root, block: str) -> None:
        page = root / REPAIRS
        text = page.read_text(encoding="utf-8")
        first = text.index("\n## ") + 1
        page.write_text(text[:first] + block + text[first:], encoding="utf-8")

    def test_a_tilde_line_inside_a_backtick_fence_does_not_close_it(self) -> None:
        root = self.forest()
        before = parse_page(self.text(root, REPAIRS)).section_names()
        self.with_block(root, self.FENCE)
        self.assertEqual(parse_page(self.text(root, REPAIRS)).section_names(), before)

    def test_forest_check_stays_clean_on_a_leaf_with_a_code_block_that_holds_a_tilde_line(self) -> None:
        root = self.forest()
        self.with_block(root, self.FENCE)
        self.assertEqual(self.check(root), [])

    def test_a_shorter_fence_inside_a_longer_one_does_not_close_it(self) -> None:
        root = self.forest()
        before = parse_page(self.text(root, REPAIRS)).section_names()
        self.with_block(root, self.LONG_FENCE)
        self.assertEqual(parse_page(self.text(root, REPAIRS)).section_names(), before)

class PlanFile(StructureCase):
    def test_a_plan_whose_argument_has_the_wrong_type_is_refused_by_code(self) -> None:
        root = self.forest()
        for operation in ({"op": "leaf", "source": REPAIRS, "target": 5},
                          {"op": "move-branch", "branch": None, "tree": "admin"},
                          {"op": "set", "path": REPAIRS, "about": ["odile-brask"]}):
            with self.subTest(operation=operation):
                with self.assertRaises(move.MemoryForestError) as refused:
                    move.execute(root, "plan", operations=[operation], dry_run=True, today=TODAY)
                self.assertEqual(refused.exception.code, "plan_file_invalid")


class SetAbout(StructureCase):
    def test_setting_about_brings_the_named_subjects_pointers_up_to_the_pages(self) -> None:
        """Odile Brask becomes a branch subject of `people`; a leaf of `studio` is then set to be about her."""
        root = self.forest()
        move.execute(root, "promote", subject="odile-brask", today=TODAY)
        self.assertEqual(self.check(root), [])
        move.execute(root, "set", path=REPAIRS, about="odile-brask", today=TODAY)
        self.assertIn("about: odile-brask\n", self.text(root, REPAIRS))
        self.assertEqual(self.check(root), [])
        self.assertIn(f"`{REPAIRS}`", self.text(root, "03 mtm/people/odile-brask.md").split("## Pointers", 1)[1])


if __name__ == "__main__":
    import unittest

    unittest.main()
