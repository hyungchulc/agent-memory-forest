"""A second round after the 1.0.0b2 review: what the first round left reproduced and unfixed.

A phone number with a date written after it, a rename of an agent the forest holds nothing of, a leaf
whose frontmatter names its subject twice, a leaf moved out of its subject's home, a reason that holds a
wikilink, and three readers that closed a fenced block at any fence line. Every number is made up.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bounds  # noqa: E402,F401  every invocation has a deadline

from test_v1_intake import IntakeTestCase, record  # noqa: E402
from v1_support import ForestTestCase  # noqa: E402

from memory_forest import checks, credentials, move, numbers, registry, retract, search, view  # noqa: E402
from memory_forest.config import DEFAULT_CONFIG, load_config  # noqa: E402
from memory_forest.model import parse_page  # noqa: E402
from memory_forest.plan import Plan  # noqa: E402

PHONE = "+64 21 555 0199"
PHONE_DIGITS = PHONE.replace(" ", "")  # the same made-up number with no spaces


def shown(text: str) -> str:
    return credentials.shown(text, config=DEFAULT_CONFIG)


class DateReads:
    """The pattern of a date after a number, noting how far a search for it was allowed to read."""

    def __init__(self, pattern: re.Pattern[str]) -> None:
        self.pattern = pattern
        self.calls = 0
        self.furthest = 0

    def match(self, text: str, pos: int = 0) -> re.Match[str] | None:
        self.calls += 1
        return self.pattern.match(text, pos)

    def search(self, text: str, pos: int = 0, endpos: int | None = None) -> re.Match[str] | None:
        self.calls += 1
        last = len(text) if endpos is None else endpos
        self.furthest = max(self.furthest, last - pos)
        return self.pattern.search(text, pos, last)


class PhoneBeforeADateTests(unittest.TestCase):
    def test_an_international_phone_number_followed_by_a_date_is_starred(self) -> None:
        for phone, text in ((PHONE_DIGITS, f"{PHONE_DIGITS} 2051-03-02T09:10 missed call"),
                            (PHONE, f"Marit called from {PHONE} 2051-03-02."),
                            (PHONE, f"{PHONE}  2051.03.02 no answer"),
                            ("+64 (21) 555-0199", "+64 (21) 555-0199 2051/03/02, twice")):
            with self.subTest(text=text):
                starred, kinds = numbers.star_numbers(text, config=DEFAULT_CONFIG)
                self.assertEqual(dict(kinds), {"phone": 1})
                self.assertNotIn(phone, starred)
                self.assertNotIn(phone, shown(text))

    def test_the_date_after_the_number_stays_as_it_is(self) -> None:
        starred, _kinds = numbers.star_numbers(f"Marit called from {PHONE} 2051-03-02.", config=DEFAULT_CONFIG)
        self.assertEqual(starred, "Marit called from +64 ** *** 0199 2051-03-02.")

    def test_a_run_of_too_many_digits_with_no_date_in_it_is_no_phone_number(self) -> None:
        for text in ("+1234 5678 9012 3456 7890", "+64 21 555 0199 2051 0302 77"):
            with self.subTest(text=text):
                self.assertNotIn("phone", numbers.star_numbers(text, config=DEFAULT_CONFIG)[1])

    def test_a_number_alone_is_starred_as_before(self) -> None:
        self.assertEqual(numbers.star_numbers(f"call {PHONE}", config=DEFAULT_CONFIG)[0], "call +64 ** *** 0199")

    def test_a_long_number_is_read_for_a_date_no_further_than_its_own_end(self) -> None:
        """A page of numbers too long to be phone numbers is not read to its end once for each of them."""
        long_run = "+" + "1234567890" * 2
        text = "".join(f"- ref {long_run}{count:04d} was logged\n" for count in range(40)) + f"{PHONE} 2051-03-02\n"
        reads = DateReads(numbers._DATE_AFTER_RE)
        with mock.patch.object(numbers, "_DATE_AFTER_RE", reads):
            starred, kinds = numbers.star_numbers(text, config=DEFAULT_CONFIG)
        self.assertEqual(dict(kinds).get("phone"), 1)
        self.assertTrue(starred.endswith("+64 ** *** 0199 2051-03-02\n"), starred[-60:])
        self.assertGreater(reads.calls, 0)
        self.assertLessEqual(reads.furthest, 64)

    def test_a_run_of_spaces_inside_a_long_number_is_tried_once(self) -> None:
        for after, phones in (("7 end", 0), ("2051-03-02 end", 1)):
            text = "ref +" + ("1234567890" * 2 if not phones else PHONE_DIGITS[1:]) + " " * 300 + after + "\n"
            with self.subTest(text=text[:40] + after):
                reads = DateReads(numbers._DATE_AFTER_RE)
                with mock.patch.object(numbers, "_DATE_AFTER_RE", reads):
                    _starred, kinds = numbers.star_numbers(text, config=DEFAULT_CONFIG)
                self.assertEqual(dict(kinds).get("phone", 0), phones)
                self.assertEqual(reads.calls, 1)


class RenameOfAnUnknownAgentTests(IntakeTestCase):
    """The one lane of this forest is the lane of ``ses-kiln-1``'s agent; ``dawn-bot`` wrote nothing."""

    def setUp(self) -> None:
        super().setUp()
        self.source = self.base / "records"
        self.source.mkdir()
        self.root = self.forest(self.tool(self.source))
        self.turn_on(self.root)
        (self.source / "ok.jsonl").write_text(record(id="k1"), encoding="utf-8")
        self.assertEqual(self.invoke(self.root, "--from", "jsonl", "--once")[0], 0)
        self.lanes = sorted(path.name for path in (self.root / "06 istm").iterdir() if path.is_dir())
        self.assertEqual(len(self.lanes), 1)

    def test_it_is_refused_by_its_own_code_and_not_as_a_busy_file(self) -> None:
        code, out, err = self.invoke(self.root, "rename-agent", "dawn-bot", "counter-bot")
        self.assertNotEqual(code, 0)
        self.assertIn("intake_agent_unknown", err)
        self.assertNotIn("file_busy", err)  # nothing went away while it was used, and no retry helps
        self.assertNotIn("next: retry", err)
        self.assertEqual(out, "")

    def test_onto_a_lane_that_exists_it_is_not_called_renamed(self) -> None:
        code, out, err = self.invoke(self.root, "rename-agent", "dawn-bot", self.lanes[0])
        self.assertNotEqual(code, 0, out)
        self.assertIn("intake_agent_unknown", err)
        self.assertNotIn("renamed", out)

    def test_a_refused_rename_leaves_nothing_behind(self) -> None:
        self.invoke(self.root, "rename-agent", "dawn-bot", "counter-bot")
        self.invoke(self.root, "rename-agent", "dawn-bot", self.lanes[0])
        self.assertFalse((self.root / ".forest" / "intake" / "renames").exists())
        self.assertEqual(sorted(path.name for path in (self.root / "06 istm").iterdir() if path.is_dir()), self.lanes)


class EntityWrittenTwiceTests(ForestTestCase):
    """A hand edit left ``entity:`` twice in a leaf's frontmatter. The first is the one a move rewrites."""

    LEAF = "04 stm/studio/kiln-two/settings.md"

    def forest(self):
        root = self.copy_synthetic()
        page = root / self.LEAF
        text = page.read_text(encoding="utf-8")
        self.assertIn("entity: kiln-two\n", text)
        page.write_text(text.replace("entity: kiln-two\n", "entity: kiln-two\nentity: odile-brask\n", 1),
                        encoding="utf-8")
        return root

    def test_the_registry_and_a_plan_give_the_leaf_to_the_same_subject(self) -> None:
        root = self.forest()
        built = registry.build(root)
        plan = Plan.open(root, config=load_config(root))
        for subject, holds in (("kiln-two", True), ("odile-brask", False)):
            with self.subTest(subject=subject):
                self.assertEqual(self.LEAF in built.subject(subject)["leaves"], holds)
                self.assertEqual(self.LEAF in plan.leaves_of(subject), holds)

    def test_the_first_of_a_key_written_twice_counts_in_every_view_of_the_frontmatter(self) -> None:
        frontmatter = parse_page("---\nentity: one\nkind: note\nentity: two\n---\n\n# Page\n").frontmatter
        self.assertEqual(frontmatter.text("entity"), "one")
        self.assertEqual(frontmatter.as_dict(), {"entity": "one", "kind": "note"})


class LeafMovedOutOfItsHomeTests(ForestTestCase):
    """``repairs.md`` is a leaf of the branch ``kiln-two``; ``cinderwell-supply`` is a leaf subject of ``admin/shops``."""

    KILN = "04 stm/studio/kiln-two"
    REPAIRS = KILN + "/repairs.md"
    SHOPS = "04 stm/admin/shops"
    TODAY = "2051-03-05"

    @staticmethod
    def snapshot(root) -> dict[str, bytes]:
        """Every file but the writer lock, which a refused move leaves empty."""
        return {path.relative_to(root).as_posix(): path.read_bytes()
                for path in sorted(root.rglob("*")) if path.is_file() and path.parent.name != "locks"}

    def problems(self, root) -> list[tuple[str, str]]:
        _, found = checks.run_checks(root, load_config(root))
        return sorted({(item.code, item.path) for item in found}
                      | {(item.code, item.path) for item in registry.check(root)})

    def test_a_move_into_another_subjects_branch_is_refused_and_writes_nothing(self) -> None:
        root = self.copy_synthetic()
        before = self.snapshot(root)
        with self.assertRaises(move.MemoryForestError) as caught:
            move.execute(root, "leaf", source=self.REPAIRS, target=f"{self.SHOPS}/repairs.md", today=self.TODAY)
        self.assertEqual(caught.exception.code, "leaf_outside_home")
        self.assertIn("04 stm/studio/kiln-two/", str(caught.exception))
        self.assertEqual(self.snapshot(root), before)

    def test_with_the_subject_it_takes_there_the_move_is_made_and_the_forest_checks(self) -> None:
        root = self.copy_synthetic()
        target = f"{self.SHOPS}/cinderwell-supply-repairs.md"
        move.execute(root, "leaf", source=self.REPAIRS, target=target, entity="cinderwell-supply", today=self.TODAY)
        self.assertTrue((root / target).is_file())
        self.assertEqual([code for code, _path in self.problems(root) if code != "level_due"], [])

    def test_a_new_subject_does_not_excuse_a_place_that_subject_does_not_keep(self) -> None:
        root = self.copy_synthetic()
        with self.assertRaises(move.MemoryForestError) as caught:
            move.execute(root, "leaf", source=self.REPAIRS, target=f"{self.SHOPS}/repairs.md",
                         entity="cinderwell-supply", today=self.TODAY)
        self.assertEqual(caught.exception.code, "leaf_outside_home")

    def test_a_leaf_that_lies_outside_its_home_already_may_be_moved(self) -> None:
        """The way back is a move too, and it is often one step of a plan."""
        root = self.copy_synthetic()
        stray = f"{self.KILN}/kiln-shelves.md"
        (root / stray).write_text(
            "---\nentity: cinderwell-supply\nsubtopic: orders\nkind: purchase\nabout: none\n"
            "timezone: America/Halifax\nupdated_at: 2042-05-10\n---\n\n# Kiln shelves from Cinderwell\n\n"
            "What Juno wrote down about it.\n\n## Timeline\n\n- 2042-05-10 09:00 America/Halifax — Juno noted it.\n\n"
            "## Links\n\n- up: [[03 mtm/studio/kiln-two|kiln-two MTM]]\n\n## Update record\n", encoding="utf-8")
        self.assertIn(("leaf_misplaced", stray), self.problems(root))
        move.execute(root, "leaf", source=stray, target=f"{self.KILN}/shelves.md", today=self.TODAY)
        move.execute(root, "leaf", source=f"{self.KILN}/shelves.md",
                     target=f"{self.SHOPS}/cinderwell-supply-shelves.md", today=self.TODAY)
        self.assertNotIn("leaf_misplaced", [code for code, _path in self.problems(root)])

    def test_a_new_name_in_the_same_branch_moves_as_before(self) -> None:
        root = self.copy_synthetic()
        move.execute(root, "leaf", source=self.REPAIRS, target=f"{self.KILN}/fixes.md", today=self.TODAY)
        self.assertEqual(self.problems(root), [])


class WikilinkInAReasonTests(ForestTestCase):
    """A wikilink joins a page to its parent only, so a record line holds none."""

    KILN = "04 stm/studio/kiln-two"
    TODAY = "2051-03-05"

    def moved(self, why: str) -> tuple[Path, str]:
        root = self.copy_synthetic()
        move.execute(root, "leaf", source=f"{self.KILN}/repairs.md", target=f"{self.KILN}/fixes.md",
                     today=self.TODAY, why=why)
        record = [line for line in (root / self.KILN / "fixes.md").read_text(encoding="utf-8").splitlines()
                  if line.startswith(f"- {self.TODAY} ") and "Path changed" in line]
        self.assertEqual(len(record), 1)
        return root, record[0]

    def test_the_record_line_gives_the_link_as_a_code_span_and_the_forest_checks(self) -> None:
        root, line = self.moved("tidied, see [[notes]] and [[03 mtm/studio/kiln-two|the board]]")
        self.assertTrue(line.endswith("Why: tidied, see `notes` and the board (`03 mtm/studio/kiln-two`)."), line)
        _, found = checks.run_checks(root, load_config(root))
        self.assertEqual([(item.code, item.path) for item in found], [])

    def test_the_words_of_a_label_stay_in_the_record_line(self) -> None:
        """The label is often the explanation itself, so it is kept beside the target."""
        root, line = self.moved("limited the scope, see [[notes|held until the baseline is signed off]]")
        self.assertTrue(
            line.endswith("Why: limited the scope, see held until the baseline is signed off (`notes`)."), line)
        _, found = checks.run_checks(root, load_config(root))
        self.assertEqual([(item.code, item.path) for item in found], [])

    def test_a_label_that_repeats_its_target_or_is_empty_adds_nothing(self) -> None:
        _root, line = self.moved("see [[notes|notes]] and [[plans|]]")
        self.assertTrue(line.endswith("Why: see `notes` and `plans`."), line)

    def test_a_link_inside_a_label_is_written_out_first_and_none_is_left(self) -> None:
        root, line = self.moved("see [[notes|the page [[plans]] and the rest]]")
        self.assertTrue(line.endswith("Why: see the page `plans` and the rest (`notes`)."), line)
        _, found = checks.run_checks(root, load_config(root))
        self.assertEqual([(item.code, item.path) for item in found], [])

    def test_a_bracket_left_open_in_a_reason_cannot_make_a_link_of_what_is_written(self) -> None:
        root, line = self.moved("see [[a [b|one]] and two]]")
        self.assertNotRegex(line, r"\[\[[^\]]*\]\]")
        _, found = checks.run_checks(root, load_config(root))
        self.assertEqual([(item.code, item.path) for item in found], [])

    def test_a_redaction_mark_in_doubled_brackets_stays_as_it_is(self) -> None:
        _root, line = self.moved("the key was [[REDACTED]] by then")
        self.assertIn("[[REDACTED]]", line)

    def test_a_reason_without_a_link_is_written_as_before(self) -> None:
        _root, line = self.moved("the page lists fixes, not repairs [1]")
        self.assertTrue(line.endswith("Why: the page lists fixes, not repairs [1]."), line)


class FencedBlocksReadAlikeTests(unittest.TestCase):
    """A fenced block closes at a line of its own mark that is at least as long, as the page parser reads it."""

    TILDE_INSIDE = ("```", "~~~", "## Steps", "### Update record", "kept as code", "~~~", "```")
    SHORTER_INSIDE = ("````", "```", "## Steps", "### Update record", "kept as code", "```", "````")

    def test_the_body_lines_of_a_page_leave_the_whole_block_out(self) -> None:
        for block in (self.TILDE_INSIDE, self.SHORTER_INSIDE):
            with self.subTest(block=block[0] + block[1]):
                text = "# Kiln\n\nBefore the block.\n\n" + "\n".join(block) + "\n\nAfter the block.\n\n## Timeline\n\n- a day\n"
                lines = [line for _number, line in view.body_line_numbers(parse_page(text)) if line.strip()]
                self.assertEqual(lines, ["# Kiln", "Before the block.", "After the block.", "- a day"])

    def test_a_search_unit_is_not_cut_at_a_heading_inside_the_block(self) -> None:
        for block in (self.TILDE_INSIDE, self.SHORTER_INSIDE, ("~~~", "## Steps", "~~~")):
            with self.subTest(block=block[0] + block[1]):
                lines = ["# Kiln", "", *block, "", "## Timeline", "", "- a day"]
                self.assertEqual(search._heading_lines(lines), [lines.index("## Timeline")])

    def test_a_retraction_reads_no_sub_heading_inside_the_block(self) -> None:
        for block in (self.TILDE_INSIDE, self.SHORTER_INSIDE):
            with self.subTest(block=block[0] + block[1]):
                raws = [line + "\n" for line in (*block, "", "- the fact after the block")]
                self.assertEqual(retract._place_in_section(raws, len(raws) - 1), (False, ""))
                self.assertEqual(retract._place_in_section(raws, 4), (True, ""))

    def test_an_indented_block_under_a_list_item_is_still_a_block(self) -> None:
        text = "# Kiln\n\n- the steps:\n\n    ```\n    kept as code\n    ```\n\n- after\n"
        lines = [line for _number, line in view.body_line_numbers(parse_page(text)) if line.strip()]
        self.assertEqual(lines, ["# Kiln", "- the steps:", "- after"])


if __name__ == "__main__":
    unittest.main()
