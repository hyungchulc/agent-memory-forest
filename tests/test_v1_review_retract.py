"""Retraction after the 1.0.0b2 review: each test states documented behaviour the release broke.

A retracted leaf stays history when it is merged, demoted or compared for repeats; a retraction by lines
leaves headings, an entry line and an entry record alone; an empty --lines value is refused; a reason that
quotes the owner is read past a statement that says Why or Source itself. The studio, Juno, Odile and the
rest are the invented people of the synthetic forest.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bounds  # noqa: E402,F401  every invocation has a deadline

from test_v1_history import (  # noqa: E402
    OWNER_SAID, REPAIRS, SETTINGS, TODAY, HistoryTestCase, _sections, _texts,
)

from memory_forest import levels, lint, registry, retract, search, timeline  # noqa: E402
from memory_forest.errors import MemoryForestError  # noqa: E402
from memory_forest.model import parse_page  # noqa: E402

ODILE = "04 stm/people/acquaintances/odile-brask.md"
SEEN = "04 stm/people/acquaintances/seen-once-2042-q2.md"
JUNO = "04 stm/admin/self/juno-hale.md"
WORDS = "onion skins wool"


class Case(HistoryTestCase):
    def setUp(self) -> None:
        super().setUp()
        search.build(self.root)

    def held(self, path: str, first: int, last: int | None = None) -> str:
        """The complete text of the lines ``first`` to ``last`` of a page, as ``--expect`` is to give it."""
        lines = (self.root / path).read_text(encoding="utf-8").splitlines()
        return "\n".join(lines[first - 1:(last or first)])

    def default_search_says(self, words: str, needle: str) -> list[str]:
        """The pages a search without history answers with ``needle`` from, after a new index build."""
        search.build(self.root)
        found = search.query(self.root, words)
        return sorted({path for path, section in _sections(found) if needle in section["text"]})


class RetractedLeafFoldedIntoAnotherPage(Case):
    """A leaf retracted whole is history. Folding it into another page must not make it current again."""

    def test_1_merge_does_not_make_a_retracted_leaf_current_again(self) -> None:
        self.assertEqual(self.default_search_says(WORDS, "onion skins"), [ODILE])
        retract.execute(self.root, ODILE, reason=OWNER_SAID, today=TODAY)
        self.assertEqual(self.default_search_says(WORDS, "onion skins"), [])
        code, _out, err = self.cli("move", "merge", "juno-hale", "odile-brask", "--why", "one person, two names")
        if code != 0:
            return  # a refusal is a right answer too
        # Observed on 1.0.0b2: ['04 stm/admin/self/juno-hale.md'], with no status on the section.
        self.assertEqual(self.default_search_says(WORDS, "onion skins"), [], err)

    def test_2_demote_does_not_make_a_retracted_leaf_current_again(self) -> None:
        retract.execute(self.root, ODILE, reason=OWNER_SAID, today=TODAY)
        self.assertEqual(levels.check(self.root), [])
        code, _out, err = self.cli("collections", "demote", "odile-brask", "--why", "seen once")
        if code != 0:
            return  # a refusal is a right answer too
        # Observed on 1.0.0b2: the collection page answers with the retracted text as current ...
        self.assertEqual(self.default_search_says(WORDS, "onion skins"), [], err)

    def test_3_demote_of_a_retracted_leaf_counts_its_days_again(self) -> None:
        retract.execute(self.root, ODILE, reason=OWNER_SAID, today=TODAY)
        self.assertEqual(levels.check(self.root), [])
        code, _out, _err = self.cli("collections", "demote", "odile-brask", "--why", "seen once")
        if code != 0:
            return
        # ... and `forest check` now says the entry is due to be admitted as a leaf again (2 distinct days).
        self.assertEqual([(due.subject, due.action) for due in levels.check(self.root)], [])
        self.assertEqual(self.cli("check")[0], 0)

    def test_4_a_timeline_leaves_the_retracted_leaf_out_after_demote(self) -> None:
        retract.execute(self.root, ODILE, reason=OWNER_SAID, today=TODAY)
        self.assertNotIn("onion skins", _texts(timeline.subject(self.root, "odile-brask")))
        if self.cli("collections", "demote", "odile-brask", "--why", "seen once")[0] != 0:
            return
        search.build(self.root)
        self.assertNotIn("onion skins", _texts(timeline.subject(self.root, "odile-brask")))


class CollectionEntryLine(Case):
    """`- entry: `<id>` · <type>` is the line the registry reads an entry from (a line the tools keep)."""

    def test_the_entry_line_of_a_collection_entry_is_not_retracted(self) -> None:
        number = self.line_of(SEEN, "- entry: `pell-arrowsmith`")
        line = (self.root / SEEN).read_text(encoding="utf-8").splitlines()[number - 1]
        self.assertEqual(registry.check(self.root), [])
        try:
            retract.execute(self.root, SEEN, lines=f"{number}-{number}", expect=line, reason=OWNER_SAID, today=TODAY)
        except MemoryForestError:
            pass  # a refusal is the right answer
        # Observed on 1.0.0b2: the retraction is written and the registry then rejects the page.
        self.assertEqual([(problem.code, problem.path) for problem in registry.check(self.root)], [])
        self.assertEqual([(hit.code, hit.path) for hit in lint.lint(self.root).hits], [])
        self.assertEqual(self.cli("check")[0], 0)


class RefusedThoughTheReasonGivesTheOwnersWords(Case):
    """`reason_missing` is for a reason without the owner's words. OWNER_SAID has them."""

    def add(self, old: str, new: str) -> None:
        page = self.root / SETTINGS
        page.write_text(page.read_text(encoding="utf-8").replace(old, new, 1), encoding="utf-8")
        search.build(self.root)
        self.assertEqual([(hit.code, hit.path) for hit in lint.lint(self.root).hits], [])

    def retracted(self, opening: str, expect: str) -> int:
        number = self.line_of(SETTINGS, opening)
        result = retract.execute(self.root, SETTINGS, lines=f"{number}-{number}", expect=expect, reason=OWNER_SAID,
                                 today=TODAY)
        return result["result"]["retracted"]

    def test_1_a_line_under_a_sources_heading(self) -> None:
        self.add("## Timeline", "## Sources\n\n- The cone chart on the studio wall.\n\n## Timeline")
        # Observed on 1.0.0b2: MemoryForestError reason_missing.
        self.assertEqual(self.retracted("- The cone chart", "The cone chart on the studio wall."), 1)

    def test_2_a_statement_that_gives_its_own_why(self) -> None:
        line = "- Slow cool below 900 °C. Why: the celadon pinholes otherwise."
        self.add("- Bisque loads: 1,000 °C, unchanged.", "- Bisque loads: 1,000 °C, unchanged.\n" + line)
        # Observed on 1.0.0b2: MemoryForestError reason_missing.
        self.assertEqual(self.retracted("- Slow cool", line[2:]), 1)

    def test_3_the_same_line_under_another_heading_is_retracted(self) -> None:
        # The control: only the heading's name differs from test_1.
        self.add("## Timeline", "## Notes\n\n- The cone chart on the studio wall.\n\n## Timeline")
        self.assertEqual(self.retracted("- The cone chart", "The cone chart on the studio wall."), 1)


class EmptyLines(Case):
    """`--lines` written other than A-B is `read_lines`; only a call without `--lines` retracts a leaf whole."""

    def test_1_an_empty_lines_value_does_not_retract_the_whole_leaf(self) -> None:
        for value in ("", " "):
            with self.subTest(lines=value):
                with self.assertRaises(MemoryForestError) as refused:
                    retract.execute(self.root, REPAIRS, lines=value, expect="Juno fitted the two new elements",
                                    reason=OWNER_SAID, today=TODAY, dry_run=True)
                self.assertEqual(refused.exception.code, "read_lines")

    def test_2_the_command_with_an_empty_lines_value(self) -> None:
        code, out, err = self.cli("retract", REPAIRS, "--lines", "", "--expect", "Juno fitted the two new elements",
                                  "--reason", OWNER_SAID)
        # Observed on 1.0.0b2: exit 0, "retracted the whole leaf of 04 stm/studio/kiln-two/repairs.md".
        self.assertNotEqual(parse_page((self.root / REPAIRS).read_text(encoding="utf-8")).field("status"), "retracted",
                            out + err)
        self.assertEqual(code, 2, out + err)
        self.assertIn("read_lines", err)


class SectionEmptiedByARetraction(Case):
    """Every line of a section may be retracted (tests/test_v1_history.py). The page must still be workable."""

    def test_demote_after_every_line_of_a_section_was_retracted(self) -> None:
        first = self.line_of(ODILE, "On 2042-04-17 Odile stopped")
        retract.execute(self.root, ODILE, lines=f"{first}-{first + 1}", expect=self.held(ODILE, first, first + 1),
                        reason=OWNER_SAID, today=TODAY)
        self.assert_forest_sound()
        code, out, err = self.cli("collections", "demote", "odile-brask", "--why", "seen once")
        # Observed on 1.0.0b2: exit 2, plan_check_failed (lines_lost: ... e.g. 'At the market'), next: report.
        self.assertNotIn("plan_check_failed", err)
        self.assertEqual(code, 0, out + err)


class SubHeadings(Case):
    """A heading is not retracted (tools.md, What it refuses), and an update record is not retracted from."""

    def test_1_a_sub_heading_of_a_leaf_is_a_heading(self) -> None:
        page = self.root / REPAIRS
        page.write_text(page.read_text(encoding="utf-8").replace(
            "Juno fitted the two new elements herself", "### The fix\n\nJuno fitted the two new elements herself", 1),
            encoding="utf-8")
        search.build(self.root)
        self.assertEqual([(hit.code, hit.path) for hit in lint.lint(self.root).hits], [])
        number = self.line_of(REPAIRS, "### The fix")
        # Observed on 1.0.0b2: written, with the record line `removed "### The fix"`.
        with self.assertRaises(MemoryForestError) as refused:
            retract.execute(self.root, REPAIRS, lines=f"{number}-{number}", expect=self.held(REPAIRS, number),
                            reason=OWNER_SAID, today=TODAY)
        self.assertEqual(refused.exception.code, "arguments_invalid")

    def test_2_the_update_record_of_a_collection_entry_is_not_retracted_from(self) -> None:
        self.assertEqual(self.cli("collections", "demote", "odile-brask", "--why", "seen once")[0], 0)
        search.build(self.root)
        number = self.line_of(SEEN, "### Update record")
        # Observed on 1.0.0b2: written, with the record line `removed "### Update record"`; the entry's own
        # record lines are then plain lines of the entry.
        with self.assertRaises(MemoryForestError) as refused:
            retract.execute(self.root, SEEN, lines=f"{number}-{number}", expect=self.held(SEEN, number),
                            reason=OWNER_SAID, today=TODAY)
        self.assertEqual(refused.exception.code, "arguments_invalid")

    def test_3_a_line_of_an_entrys_update_record_is_refused_as_what_it_is(self) -> None:
        self.assertEqual(self.cli("collections", "demote", "odile-brask", "--why", "seen once")[0], 0)
        search.build(self.root)
        number = self.line_of(SEEN, "- 2042-05-14 — admitted from the collection")
        with self.assertRaises(MemoryForestError) as refused:
            retract.execute(self.root, SEEN, lines=f"{number}-{number}", expect=self.held(SEEN, number),
                            reason=OWNER_SAID, today=TODAY)
        # Observed on 1.0.0b2: reason_missing (the line's own `Why:` trips the check), though the reason is right.
        self.assertEqual(refused.exception.code, "arguments_invalid")


class ResolveAfterARetraction(Case):
    """The page has not moved (tools.md): the copy kept before a retraction archives nothing of the forest."""

    def test_an_address_on_the_page_is_not_told_as_archived(self) -> None:
        from memory_forest import movelog

        addresses = [f"{SETTINGS}#timeline", f"{SETTINGS}#no-such-id", f"{SEEN}#odile-brask"]
        before = {address: movelog.resolve(self.root, address).status for address in addresses}
        self.assertEqual(set(before.values()), {"unknown"})
        bisque = self.line_of(SETTINGS, "- Bisque loads: 1,000 °C")
        retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}", expect=self.held(SETTINGS, bisque),
                        reason=OWNER_SAID, today=TODAY)
        mugs = self.line_of(SEEN, "Bought two speckled mugs")
        retract.execute(self.root, SEEN, lines=f"{mugs}-{mugs + 1}", expect=self.held(SEEN, mugs, mugs + 1),
                        reason=OWNER_SAID, today=TODAY)
        self.assertEqual(movelog.resolve(self.root, SETTINGS).status, "current")
        # Observed on 1.0.0b2: each is now "archived", with the copy kept for the retraction as its archive entry.
        after = {address: movelog.resolve(self.root, address).status for address in addresses}
        self.assertEqual(after, before)
        code, out, _err = self.cli("move", "resolve", f"{SETTINGS}#timeline")
        self.assertNotIn("archived", out)


class RepeatsAndARetractedLeaf(Case):
    """`forest repeats apply` keeps one home for a line. A retracted leaf is history and is no home."""

    PROFILE = "04 stm/studio/kiln-two/profile.md"
    ORDERED = "- 2042-05-08 — two replacement elements ordered: recorded in `04 stm/admin/shops/cinderwell-supply.md`."
    FIRED = ("- 2042-05-13 — first firing after the repair: recorded in "
             "`04 stm/kiln-bot/firing-runs/glaze-firing-runs.md`.")

    def setUp(self) -> None:
        super().setUp()
        # The profile holds the reference line the repairs leaf holds; the repairs leaf names one page more,
        # which makes it the subject's index leaf.
        profile, repairs = self.root / self.PROFILE, self.root / REPAIRS
        profile.write_text(profile.read_text(encoding="utf-8").replace("\n## Timeline", f"\n{self.ORDERED}\n\n## Timeline", 1),
                           encoding="utf-8")
        repairs.write_text(repairs.read_text(encoding="utf-8").replace(self.ORDERED, f"{self.ORDERED}\n{self.FIRED}", 1),
                           encoding="utf-8")

    def test_a_line_of_a_current_leaf_is_not_taken_out_for_its_copy_in_a_retracted_leaf(self) -> None:
        words, needle = "two replacement elements ordered", "replacement elements ordered"
        self.assertEqual(self.default_search_says(words, needle), [self.PROFILE, REPAIRS])
        retract.execute(self.root, REPAIRS, reason=OWNER_SAID, today=TODAY)
        self.assertEqual(self.default_search_says(words, needle), [self.PROFILE])
        code, out, err = self.cli("repeats", "apply")
        self.assertEqual(code, 0, out + err)
        # Observed on 1.0.0b2: "profile.md: 1 lines taken out, kept in 04 stm/studio/kiln-two/repairs.md",
        # and no search without history returns the line any more.
        self.assertIn(self.ORDERED, (self.root / self.PROFILE).read_text(encoding="utf-8"), out)
        self.assertEqual(self.default_search_says(words, needle), [self.PROFILE])


class CurrentLinesMergedIntoARetractedLeaf(Case):
    """Only `forest retract`, at the owner's word, makes a statement history (contract, section 4)."""

    def test_merge_into_a_subject_whose_leaf_is_retracted_does_not_retract_the_other_subjects_lines(self) -> None:
        self.assertEqual(self.default_search_says(WORDS, "onion skins"), [ODILE])
        retract.execute(self.root, JUNO, reason=OWNER_SAID, today=TODAY)
        code, _out, err = self.cli("move", "merge", "juno-hale", "odile-brask", "--why", "one person, two names")
        if code != 0:
            self.assertEqual(self.default_search_says(WORDS, "onion skins"), [ODILE])
            return  # a refusal is a right answer too
        # Observed on 1.0.0b2: exit 0, and [] (the lines now stand in the retracted leaf and answer only a
        # search with history, marked `retracted`, though nobody retracted them).
        self.assertNotEqual(self.default_search_says(WORDS, "onion skins"), [], err)


if __name__ == "__main__":
    import unittest

    unittest.main()
