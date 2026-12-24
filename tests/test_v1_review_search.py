"""Search and history after the 1.0.0b2 review: each test states documented behaviour the release broke.

A paragraph under a superseded Timeline line, a superseded leaf in a timeline, a run of characters inside
unspaced text, a timeline's limit, and a subject's timeline after a record trim. The pottery studio, Juno,
Kiln Two and the workshop are the invented forests of ``examples/`` and of the record tests.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bounds  # noqa: E402,F401  every invocation has a deadline

from test_v1_history import OLD, OLD_LEAF, SETTINGS, HistoryTestCase, _sections, _texts  # noqa: E402
from test_v1_record import STAND_UP, change  # noqa: E402
from v1_checks_support import STAND, CheckForestTestCase, leaf  # noqa: E402

from memory_forest import lint, record, search, timeline  # noqa: E402

INTRO = "The firing limits Juno has set for Kiln Two.\n"
SUPERSEDED_LINE = "- [superseded 2042-05-14] 2042-03-01 America/Halifax — Juno set glaze loads to cone 6 (1,222 °C).\n"
# A superseded leaf with a Timeline of its own: the whole page is history.
OLD_WITH_TIMELINE = OLD_LEAF.replace(
    "## Links\n",
    "## Timeline\n\n- 2042-02-01 America/Halifax — Juno set glaze loads to the cone 04 quillmark schedule.\n\n## Links\n",
)


class SweepCase(HistoryTestCase):
    def edit(self, path: str, old: str, new: str) -> None:
        page = self.root / path
        text = page.read_text(encoding="utf-8")
        self.assertIn(old, text)
        page.write_text(text.replace(old, new, 1), encoding="utf-8")

    def lint_hits(self) -> list[tuple[str, str, int | None]]:
        return [(hit.code, hit.path, hit.line) for hit in lint.lint(self.root).hits]


class TextUnderASupersededLine(SweepCase):
    def test_a_paragraph_of_a_superseded_item_after_a_blank_line_is_history_too(self) -> None:
        """contract, section 4, Changes: "a [superseded YYYY-MM-DD] Timeline line, with the lines under it"
        is history. A second paragraph of the same list item (a blank line, then a line indented under the
        item) was still returned as current text."""
        self.edit(SETTINGS, SUPERSEDED_LINE,
                  SUPERSEDED_LINE + "\n  The zorblat schedule held it there through the first winter.\n")
        search.build(self.root)
        self.assertEqual(self.lint_hits(), [])
        default = search.query(self.root, "zorblat")
        self.assertEqual([(path, section["address"], section.get("status")) for path, section in _sections(default)],
                         [(SETTINGS, f"{SETTINGS}#timeline", "superseded")])
        self.assertTrue(_texts(default).startswith("- [superseded 2042-05-14]"))
        code, out, _err = self.cli("search", "zorblat")
        self.assertEqual(code, 0)
        self.assertIn(f"[superseded, now in {SETTINGS}#update-record]", out)

    def test_with_history_that_paragraph_is_part_of_the_superseded_line(self) -> None:
        self.edit(SETTINGS, SUPERSEDED_LINE,
                  SUPERSEDED_LINE + "\n  The zorblat schedule held it there through the first winter.\n")
        search.build(self.root)
        history = search.query(self.root, "zorblat", include_history=True)
        statuses = {section["status"] for _path, section in _sections(history) if "zorblat" in section["text"]}
        self.assertEqual(statuses, {"superseded"})


class TimelineOfASupersededLeaf(SweepCase):
    def setUp(self) -> None:
        super().setUp()
        (self.root / OLD).write_text(OLD_WITH_TIMELINE, encoding="utf-8")
        search.build(self.root)

    def marks(self, payload: dict) -> list[tuple[str, bool]]:
        """For each section of the superseded leaf: its address, and whether anything says it is superseded."""
        return [(section["address"], section.get("status") == "superseded" or "superseded" in section["text"])
                for path, section in _sections(payload) if path == OLD]

    def test_a_subject_timeline_marks_a_superseded_leaf(self) -> None:
        """contract, section 4, Changes: "A timeline is the course of things: it keeps what was superseded,
        with its mark". A superseded line keeps its ``[superseded …]`` prefix; a superseded leaf comes back
        with nothing that says so (its mark is in the frontmatter, which no section holds)."""
        shown = self.marks(timeline.subject(self.root, "kiln-two"))
        self.assertTrue(shown, "the timeline keeps what was superseded")
        self.assertEqual([address for address, marked in shown if not marked], [])

    def test_a_dated_timeline_marks_a_superseded_leaf(self) -> None:
        shown = self.marks(timeline.query(self.root, "2042-02-01"))
        self.assertTrue(shown, "the timeline keeps what was superseded")
        self.assertEqual([address for address, marked in shown if not marked], [])


class UnspacedText(SweepCase):
    def test_a_run_of_three_or_more_characters_is_found_inside_unspaced_text(self) -> None:
        """tools.md, `forest index status`: with ``trigram+unicode61`` "a run of three or more characters is
        found inside unspaced text". Thai is written without spaces; a word inside a longer run is not found."""
        self.edit(SETTINGS, INTRO, INTRO + "\nเตาเผาเซรามิกขนาดใหญ่ของสตูดิโอ\n")
        search.build(self.root)
        if "trigram" not in search.status(self.root)["tokenizer"]:
            self.skipTest("this SQLite has no trigram tokenizer")
        whole = search.query(self.root, "เตาเผาเซรามิกขนาดใหญ่ของสตูดิโอ")
        self.assertIn(SETTINGS, {path for path, _section in _sections(whole)})  # the page is indexed
        inside = search.query(self.root, "เซรามิก")
        self.assertIn(SETTINGS, {path for path, _section in _sections(inside)})
        self.assertIn("เซรามิก", _texts(inside))


class TimelineLimit(SweepCase):
    """`forest search --limit 0` is refused (`search_limit`: "The limit is at least 1."). A timeline takes
    `--limit` too ("how many pages to return") and answers a limit below 1 with exit 0: nothing for 0, and
    for -N every page but the last N."""

    def test_a_timeline_limit_below_one_is_refused_as_a_search_limit_is(self) -> None:
        search.build(self.root)
        self.assertEqual(self.cli("search", "cone", "--limit", "0")[0], 2)  # the search refuses
        full = {page["path"] for page in timeline.query(self.root, "2042-05-14")["results"]}
        self.assertGreater(len(full), 3)
        for limit in ("0", "-3"):
            for words in (("timeline", "query", "2042-05-14"), ("timeline", "subject", "kiln-two")):
                with self.subTest(limit=limit, command=words[1]):
                    code, out, err = self.cli(*words, "--limit", limit)
                    self.assertEqual(code, 2, (out + err)[:200])
                    self.assertIn("search_limit", out + err)


class SubjectTimelineAfterATrim(CheckForestTestCase):
    def test_a_subjects_timeline_still_shows_the_changes_a_trim_moved_out(self) -> None:
        """contract.md:754: "`forest timeline subject <id>` reads the changes in a page's history file ... as
        well as those on the page, so a subject's history stays whole after a trim"."""
        lines = [change(f"2051-01-{day:02d}") for day in range(1, 29)]
        root = self.workshop({STAND: leaf("truing-stand", STAND_UP, record="\n".join(lines))})
        search.build(root)

        def shown() -> str:
            found = timeline.subject(root, "truing-stand")
            return "\n".join(section["text"] for page in found["results"] for section in page["sections"])

        before = shown()
        self.assertTrue(all(line in before for line in lines))  # whole before the trim
        result = record.trim_page(root, STAND)
        moved = list(result.plan.moved)
        self.assertTrue(result.written and moved)
        self.assertEqual([line.render() for line in record.archived_record_lines(root, STAND)], moved)
        search.build(root)
        after = shown()
        missing = [line for line in moved if line not in after]
        self.assertEqual(missing[:2], [], f"{len(missing)} of {len(moved)} moved changes are no longer in the timeline")


if __name__ == "__main__":
    import unittest

    unittest.main()
