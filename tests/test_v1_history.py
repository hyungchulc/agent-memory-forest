"""What a search answers with (what holds now, then what it was before, marked), and retraction at the owner's word.

The pottery studio, Juno, Kiln Two and the bots are invented (the synthetic forest of ``examples/``).
Nothing here is a real person, studio or transcript.
"""

from __future__ import annotations

import bounds  # every invocation has a deadline

import json
import sys
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_v1_find import held_in_thread  # noqa: E402
from test_v1_move import moves, snapshot  # noqa: E402
from v1_support import ForestTestCase  # noqa: E402

from memory_forest import (  # noqa: E402
    archive, embeddings, levels, lint, maps, mcp, movelog, record, registry, retract, search, timeline, validate,
)
from memory_forest.cli import forest_main  # noqa: E402
from memory_forest.config import load_config  # noqa: E402
from memory_forest.errors import MemoryForestError  # noqa: E402
from memory_forest.locking import hold_lock  # noqa: E402
from memory_forest.model import parse_page  # noqa: E402

TODAY = "2042-06-01"
SETTINGS = "04 stm/studio/kiln-two/settings.md"
REPAIRS = "04 stm/studio/kiln-two/repairs.md"
OLD = "04 stm/studio/kiln-two/first-limits.md"
STUDIO_LTM = "02 ltm/studio_LTM.md"
BOARD = "03 mtm/studio/kiln-two.md"
OWNER_SAID = 'Juno said "that was never the limit"'
BISQUE = "Bisque loads: 1,000 °C, unchanged."

# A leaf a newer leaf replaced: the whole page is history. The cone is one no other page names.
OLD_LEAF = f"""---
entity: kiln-two
subtopic: first-limits
kind: rule
about: none
timezone: America/Halifax
updated_at: 2042-02-01
status: superseded
superseded_by: {SETTINGS}
---

# Kiln Two first firing limits

- Glaze loads: cone 04 quillmark schedule, the limit of the first winter.

## Links

- up: [[03 mtm/studio/kiln-two|kiln-two MTM]]
"""
SOAK = "04 stm/studio/kiln-two/soak.md"
SOAK_QUESTION = "how long is the soak time"


def _soak_leaf(*values: tuple[str, str], recorded: int | None = None) -> str:
    """A leaf whose one value changed on each day given: the last one holds, the others are superseded.
    ``recorded`` is how many of the changes, the newest ones, the record still holds (all without it)."""
    timeline, record = [], []
    for number, (day, value) in enumerate(values):
        mark = f"[superseded {values[number + 1][0]}] " if number + 1 < len(values) else ""
        timeline.append(f"- {mark}{day} America/Halifax — Juno set the soak time to {value}.\n")
        if number:
            record.append(f'- {day} — soak time: was "Soak time: {values[number - 1][1]}.", '
                          f'now "Soak time: {value}.". Why: Juno said so in the studio chat.\n')
    if recorded is not None:
        record = record[len(record) - recorded:]
    return f"""---
entity: kiln-two
subtopic: soak
kind: rule
about: none
timezone: America/Halifax
updated_at: {values[-1][0]}
---

# Kiln Two soak time

- Soak time: {values[-1][1]}.

## Timeline

{"".join(timeline)}
## Links

- up: [[03 mtm/studio/kiln-two|kiln-two MTM]]

## Update record

{"".join(record)}"""


def _sections(payload: dict) -> list[tuple[str, dict]]:
    return [(page["path"], section) for page in payload["results"] for section in page["sections"]]


def _texts(payload: dict) -> str:
    return "\n".join(section["text"] for _path, section in _sections(payload))


def _marks(payload: dict, *, of: str | None = None) -> list[tuple]:
    """Each superseded part of an answer: its page, its first line, where the current statement stands."""
    return [(path, section["lines"][0], section["pointer"]) for path, section in _sections(payload)
            if section.get("status") == "superseded" and of in (None, path)]


def _current(payload: dict) -> list[dict]:
    """The answer without its superseded parts, and without the pages that hold nothing else."""
    pages = [{**page, "sections": [section for section in page["sections"] if "status" not in section]}
             for page in payload["results"]]
    return [page for page in pages if page["sections"]]


def _search_call(arguments: dict) -> dict:
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "memory_search", "arguments": arguments}}


class HistoryTestCase(ForestTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = self.copy_synthetic()

    def cli(self, *arguments: str) -> tuple[int, str, str]:
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = forest_main([*arguments, "--root", str(self.root)])
        return code, out.getvalue(), err.getvalue()

    def tool(self, arguments: dict) -> tuple[bool, dict]:
        reply, _version = mcp.handle_message(self.root, "studio-hub", _search_call(arguments), "stdio", "2025-11-25")
        return reply["result"]["isError"], json.loads(reply["result"]["content"][0]["text"])

    def line_of(self, path: str, opening: str) -> int:
        lines = (self.root / path).read_text(encoding="utf-8").splitlines()
        return next(number for number, line in enumerate(lines, start=1) if line.startswith(opening))

    def exact_lines(self, path: str, *numbers: int) -> list[str]:
        lines = (self.root / path).read_text(encoding="utf-8").splitlines()
        return [lines[number - 1] for number in numbers]

    def assert_forest_sound(self) -> None:
        self.assertEqual(registry.check(self.root), [])
        self.assertEqual(maps.check(self.root), [])
        self.assertEqual(levels.check(self.root), [])
        report = lint.lint(self.root)
        self.assertEqual([(hit.code, hit.path, hit.line) for hit in report.hits], [])
        self.assertEqual(self.cli("check")[0], 0)
        self.assertEqual(self.cli("archive", "check")[0], 0)


class SearchHistoryTests(HistoryTestCase):
    """What a page used to say never stands for what it says now: it comes after it, marked."""

    def setUp(self) -> None:
        super().setUp()
        (self.root / OLD).write_text(OLD_LEAF, encoding="utf-8")
        search.build(self.root)

    def test_an_old_value_alone_is_found_marked_with_where_the_current_one_stands(self) -> None:
        # Cone 6 (1,222 °C) stands only in a `[superseded …]` Timeline line and in a record's `was "…"`. The
        # record line says what was, what is and why, so it comes first.
        expected = [(SETTINGS, self.line_of(SETTINGS, "- 2042-05-14 — glaze firing limit"), SETTINGS),
                    (SETTINGS, self.line_of(SETTINGS, "- [superseded 2042-05-14]"), f"{SETTINGS}#update-record")]
        found = search.query(self.root, "1,222")
        self.assertNotIn("include_history", found)
        self.assertEqual((_current(found), _marks(found)), ([], expected))
        self.assertEqual(found["results"][0]["why"], ["words: 1,222"])
        self.assertIn('was "Glaze loads: cone 6 (1,222 °C).", now "Glaze loads: cone 5 (1,196 °C)', _texts(found))
        code, out, _err = self.cli("search", "1,222", "--json")
        self.assertEqual((code, _marks(json.loads(out))), (0, expected))
        failed, body = self.tool({"words": "1,222"})
        self.assertEqual((failed, _marks(body)), (False, expected))

    def test_a_superseded_leaf_is_found_marked_with_its_successor(self) -> None:
        found = search.query(self.root, "quillmark")
        self.assertEqual([(path, pointer) for path, _line, pointer in _marks(found)], [(OLD, SETTINGS)])
        self.assertEqual(_current(found), [])
        failed, body = self.tool({"words": "quillmark"})
        self.assertEqual((failed, _marks(body)), (False, _marks(found)))
        code, out, _err = self.cli("search", "quillmark")
        self.assertEqual(code, 0)
        self.assertIn(f"[superseded, now in {SETTINGS}]", out)

    def test_a_page_found_only_for_what_it_used_to_say_comes_after_every_current_one(self) -> None:
        question = "the quillmark schedule of the first winter"
        every = search.query(self.root, question, limit=50)["results"]
        current = len(_current({"results": every}))
        # It shares more words with the question than any other page does, and it is still the last.
        self.assertEqual([page["path"] for page in every[current:]], [OLD])
        self.assertGreater(current, 1)
        for limit, last in ((current, every[-2]["path"]), (current + 1, OLD)):
            with self.subTest(limit=limit):
                self.assertEqual(search.query(self.root, question, limit=limit)["results"][-1]["path"], last)

    def test_the_current_statement_comes_first_and_the_old_one_after_it_marked(self) -> None:
        found = search.query(self.root, "glaze loads cone 5")
        sections = [section for path, section in _sections(found) if path == SETTINGS]
        self.assertEqual([section.get("status") for section in sections], [None, None, "superseded", "superseded"])
        self.assertEqual([section["address"] for section in sections],
                         [f"{SETTINGS}#head", f"{SETTINGS}#timeline", f"{SETTINGS}#update-record", f"{SETTINGS}#timeline"])
        self.assertNotIn("1,222", sections[0]["text"] + sections[1]["text"])
        self.assertIn("cone 5 (1,196 °C)", sections[1]["text"])
        self.assertIn('was "Glaze loads: cone 6 (1,222 °C)."', sections[2]["text"])
        self.assertIn("Juno set glaze loads to cone 6 (1,222 °C).", sections[3]["text"])
        self.assertTrue(all("history" not in section for section in sections), "nothing was left out")

    def test_history_neither_finds_nor_orders_what_is_current(self) -> None:
        """The same questions to the forest without its history lines: the same pages, in the same order, for the
        same reasons, with the same current text."""
        (self.root / SOAK).write_text(_soak_leaf(("2042-05-06", "1 hour"), ("2042-05-13", "2 hours"),
                                                 ("2042-05-20", "3 hours")), encoding="utf-8")
        search.build(self.root)
        questions = ("what cone do glaze loads fire to", "glaze loads cone 6 1,222", "the big kiln", SOAK_QUESTION,
                     "soak time 1 hour", "quillmark schedule of the first winter", "Juno set the limit")
        answers = {(question, limit): search.query(self.root, question, limit=limit)
                   for question in questions for limit in (2, 50)}
        self.assertTrue(all(_marks(answers[question, 50]) for question in questions))
        (self.root / OLD).unlink()
        for page in (self.root / "04 stm").rglob("*.md"):
            lines = page.read_text(encoding="utf-8").splitlines(keepends=True)
            page.write_text("".join(line for line in lines if not line.startswith("- [superseded ")
                                    and ': was "' not in line), encoding="utf-8")
        board = self.root / BOARD
        board.write_text("".join(line for line in board.read_text(encoding="utf-8").splitlines(keepends=True)
                                 if ': was "' not in line), encoding="utf-8")
        search.build(self.root)

        def told(pages: list[dict]) -> list[tuple]:
            return [(page["path"], page["why"], [(section["address"], section["why"], section["text"])
                                                 for section in page["sections"]]) for page in pages]

        for (question, limit), answer in answers.items():
            with self.subTest(question=question, limit=limit):
                without = search.query(self.root, question, limit=limit)
                self.assertEqual(told(_current(answer)), told(_current(without)))
                self.assertLessEqual(len(answer["results"]), limit)
                # The pages found only for what they used to say stand after all of them.
                self.assertEqual([page["path"] for page in answer["results"]][:len(_current(answer))],
                                 [page["path"] for page in _current(answer)])

    def test_include_history_returns_it_with_a_status_and_a_pointer(self) -> None:
        found = search.query(self.root, "1,222", include_history=True)
        self.assertIs(found["include_history"], True)
        marked = {section["address"]: (section["status"], section.get("pointer"), section["lines"])
                  for path, section in _sections(found) if path == SETTINGS}
        line = self.line_of(SETTINGS, "- [superseded 2042-05-14]")
        record_line = self.line_of(SETTINGS, "- 2042-05-14 — glaze firing limit")
        self.assertEqual(marked, {
            f"{SETTINGS}#timeline": ("superseded", f"{SETTINGS}#update-record", [line, line]),
            f"{SETTINGS}#update-record": ("superseded", SETTINGS, [record_line, record_line]),
        })
        # A current statement found with history asked for says that it is current.
        current = search.query(self.root, "glaze loads cone 5", include_history=True)
        statuses = {section["status"] for path, section in _sections(current) if path == SETTINGS}
        self.assertEqual(statuses, {"active", "superseded"})
        self.assertTrue(all(section["status"] in {"active", "superseded", "retracted"}
                            for _path, section in _sections(current)))
        self.assertTrue(all("history" not in section for _path, section in _sections(current)))

    def test_include_history_returns_a_superseded_leaf_pointing_at_its_successor(self) -> None:
        found = search.query(self.root, "quillmark", include_history=True)
        self.assertEqual({(path, section["status"], section["pointer"]) for path, section in _sections(found)},
                         {(OLD, "superseded", SETTINGS)})
        failed, body = self.tool({"words": "quillmark", "include_history": True})
        self.assertFalse(failed)
        self.assertEqual({section["status"] for _path, section in _sections(body)}, {"superseded"})
        code, out, _err = self.cli("search", "quillmark", "--include-history")
        self.assertEqual(code, 0)
        self.assertIn(f"[superseded, now in {SETTINGS}]", out)

    def test_the_tool_refuses_an_include_history_that_is_not_true_or_false(self) -> None:
        failed, body = self.tool({"words": "cone", "include_history": "yes"})
        self.assertTrue(failed)
        self.assertEqual((body["code"], body["next"]), ("arguments_invalid", "fix"))

    def test_the_cli_prints_the_old_value_under_the_current_one_with_its_mark(self) -> None:
        code, out, _err = self.cli("search", "glaze loads cone 5")
        self.assertEqual(code, 0)
        line = self.line_of(SETTINGS, "- 2042-05-14 — glaze firing limit")
        mark = f"  {SETTINGS}#update-record lines {line}-{line} [superseded, now in {SETTINGS}]\n    - 2042-05-14"
        self.assertLess(out.index("- Glaze loads: cone 5 (1,196 °C)"), out.index(mark))
        self.assertNotIn("history left out", out)

    def test_the_tool_and_the_command_give_one_answer(self) -> None:
        for question in ("glaze loads cone 5", "1,222", "quillmark schedule"):
            with self.subTest(question=question):
                failed, body = self.tool({"words": question})
                code, out, _err = self.cli("search", question, "--as", "studio-hub", "--json")
                self.assertEqual((failed, code), (False, 0))
                self.assertTrue(_marks(body))
                self.assertEqual(json.loads(out)["results"], body["results"])


class ChangedMoreThanOnceTests(HistoryTestCase):
    """A value that changed: the one that holds now, then the earlier ones, marked. Nothing goes without a count."""

    def soak(self, *values: tuple[str, str], recorded: int | None = None) -> list[dict]:
        (self.root / SOAK).write_text(_soak_leaf(*values, recorded=recorded), encoding="utf-8")
        return self.asked()

    def asked(self) -> list[dict]:
        search.build(self.root)
        return [section for path, section in _sections(search.query(self.root, SOAK_QUESTION)) if path == SOAK]

    def told(self, sections: list[dict]) -> list[str]:
        """What each superseded part of ``sections`` says, by the first words of its line."""
        return [section["text"].split(" — ")[0] for section in sections if section.get("status") == "superseded"]

    def test_a_value_that_changed_twice_comes_with_both_earlier_ones_newest_first(self) -> None:
        sections = self.soak(("2042-05-06", "1 hour"), ("2042-05-13", "2 hours"), ("2042-05-20", "3 hours"))
        self.assertEqual([section.get("status") for section in sections],
                         [None, None, "superseded", "superseded", "superseded"])
        for section in sections[:2]:
            self.assertIn("3 hours", section["text"])
            self.assertNotIn("1 hour.", section["text"])
            self.assertNotIn("2 hours", section["text"])
        self.assertIn('was "Soak time: 2 hours.", now "Soak time: 3 hours."', sections[2]["text"])
        self.assertIn('was "Soak time: 1 hour.", now "Soak time: 2 hours."', sections[3]["text"])
        # The day the 2 hours were set fills the third place; the day of the 1 hour is counted.
        self.assertTrue(sections[4]["text"].startswith("- [superseded 2042-05-20] 2042-05-13 "))
        self.assertEqual([section["pointer"] for section in sections[2:]], [SOAK, SOAK, f"{SOAK}#update-record"])
        self.assertEqual([section.get("history") for section in sections], [None, {"superseded": 1}, None, None, None])

    def test_two_changes_of_one_day_come_newest_first(self) -> None:
        sections = self.soak(("2042-05-06", "1 hour"), ("2042-05-13", "2 hours"), ("2042-05-13", "3 hours"))
        self.assertIn('was "Soak time: 2 hours."', sections[2]["text"])
        self.assertIn('was "Soak time: 1 hour."', sections[3]["text"])

    def test_two_changes_of_one_day_are_both_told_after_the_record_was_trimmed(self) -> None:
        self.soak(("2042-05-06", "1 hour"), ("2042-05-13", "2 hours"), ("2042-05-13", "3 hours"))
        config = load_config(self.root)
        small = replace(config, limits=replace(config.limits, record_keep_bytes=130))
        self.assertTrue(record.trim_page(self.root, SOAK, config=small).written)
        sections = self.asked()
        # The record keeps the change from 2 hours to 3; the 1 hour stands in the Timeline alone.
        self.assertEqual(self.told(sections), ["- 2042-05-13", "- [superseded 2042-05-13] 2042-05-13 America/Halifax",
                                               "- [superseded 2042-05-13] 2042-05-06 America/Halifax"])
        self.assertIn("set the soak time to 1 hour.", sections[-1]["text"])
        self.assertTrue(all("history" not in section for section in sections))

    def test_a_line_superseded_on_the_day_of_another_change_is_told_too(self) -> None:
        # The vent time changed on the day the soak time did, and only the soak time has a record line.
        vent = "- [superseded 2042-05-13] 2042-05-07 America/Halifax — Juno set the vent time to 1 hour.\n"
        leaf = _soak_leaf(("2042-05-06", "1 hour"), ("2042-05-13", "2 hours"))
        (self.root / SOAK).write_text(leaf.replace("## Timeline\n\n", "## Timeline\n\n" + vent), encoding="utf-8")
        self.assertIn(vent.rstrip("\n"), [section["text"] for section in self.asked()])

    def test_the_timeline_line_is_shown_where_the_record_line_was_trimmed(self) -> None:
        sections = self.soak(("2042-05-06", "1 hour"), ("2042-05-13", "2 hours"), ("2042-05-20", "3 hours"),
                             recorded=1)
        self.assertEqual(self.told(sections), ["- 2042-05-20", "- [superseded 2042-05-20] 2042-05-13 America/Halifax",
                                               "- [superseded 2042-05-13] 2042-05-06 America/Halifax"])
        self.assertEqual(sections[-1]["pointer"], f"{SOAK}#update-record")
        self.assertTrue(all("history" not in section for section in sections))

    def test_three_parts_a_page_are_shown_and_the_rest_is_counted(self) -> None:
        days = [("2042-05-01", "1 hour"), ("2042-05-04", "2 hours"), ("2042-05-07", "3 hours"),
                ("2042-05-10", "4 hours"), ("2042-05-13", "5 hours"), ("2042-05-16", "6 hours")]
        sections = self.soak(*days)
        self.assertEqual(self.told(sections), ["- 2042-05-16", "- 2042-05-13", "- 2042-05-10"])
        # The Timeline's current section counts its own lines. The record holds nothing that is current, so what
        # the limit cut of it is counted on the last part shown.
        self.assertEqual([section.get("history") for section in sections],
                         [None, {"superseded": 5}, None, None, {"superseded": 2}])
        out = self.cli("search", SOAK_QUESTION)[1]
        self.assertEqual(out.count("(history left out: 2 superseded; --include-history shows it)"), 1)
        # Without a record, the Timeline tells the changes, and its current section counts the rest.
        sections = self.soak(*days, recorded=0)
        self.assertEqual(self.told(sections), [f"- [superseded {later}] {day} America/Halifax"
                                               for (day, _), (later, _) in reversed([*zip(days, days[1:])][2:])])
        self.assertEqual([section.get("history") for section in sections], [None, {"superseded": 2}, None, None, None])

    def test_a_line_that_shares_only_a_common_word_is_not_shown(self) -> None:
        self.soak(("2042-05-06", "1 hour"), ("2042-05-13", "2 hours"))
        page = self.root / SOAK
        page.write_text(page.read_text(encoding="utf-8") + '- 2042-05-14 — door: was "The door stays shut.", now '
                        '"The door stays shut to the end.". Why: Juno said so.\n', encoding="utf-8")
        search.build(self.root)
        found = search.query(self.root, SOAK_QUESTION)
        self.assertEqual(self.told([section for path, section in _sections(found) if path == SOAK]),
                         ["- 2042-05-13", "- [superseded 2042-05-13] 2042-05-06 America/Halifax"])
        self.assertIn("door stays shut", _texts(search.query(self.root, "door stays shut")))

    def test_a_value_first_set_tells_no_older_one(self) -> None:
        self.soak(("2042-05-06", "1 hour"), ("2042-05-13", "2 hours"))
        page = self.root / SOAK
        page.write_text(page.read_text(encoding="utf-8") + '- 2042-05-14 — soak time, `about:`: was "", now "none". '
                        "Why: a soak time names no other subject.\n", encoding="utf-8")
        search.build(self.root)
        found = search.query(self.root, SOAK_QUESTION)
        self.assertEqual(self.told([section for path, section in _sections(found) if path == SOAK]),
                         ["- 2042-05-13", "- [superseded 2042-05-13] 2042-05-06 America/Halifax"])


NOT_KEPT = ('- {day} — soak time: not kept: an earlier soak time. Why: Juno said "do not remember what the soak time '
            'was before".\n')


class ExclusionTestCase(HistoryTestCase):
    """The soak leaf with a ``not kept: …`` line in its record."""

    VALUES = (("2042-05-06", "1 hour"), ("2042-05-13", "2 hours"), ("2042-05-20", "3 hours"))

    def soak(self, *values: tuple[str, str], excluded: str | None, after: int = 0) -> None:
        """The soak leaf, with an exclusion line of the day ``excluded`` above the last ``after`` change lines."""
        head, record = _soak_leaf(*values).split("## Update record\n\n")
        lines = record.splitlines(keepends=True)
        if excluded is not None:
            lines.insert(len(lines) - after, NOT_KEPT.format(day=excluded))
        (self.root / SOAK).write_text(head + "## Update record\n\n" + "".join(lines), encoding="utf-8")
        search.build(self.root)

    def asked(self, question: str = SOAK_QUESTION, **options: object) -> list[dict]:
        return [section for path, section in _sections(search.query(self.root, question, **options)) if path == SOAK]

    def told(self, sections: list[dict]) -> list[str]:
        return [section["text"].split(" — ")[0] for section in sections if section.get("status") == "superseded"]

    def under_three_hours(self) -> None:
        """Lines under the Timeline line of the 3 hours: a trial that was superseded earlier than that line was,
        with a line of its own, and a note."""
        page, line = self.root / SOAK, "Juno set the soak time to 3 hours.\n"
        text = page.read_text(encoding="utf-8")
        self.assertEqual(text.count(line), 1)
        page.write_text(text.replace(line, line + (
            "  - [superseded 2042-05-25] 2042-05-22 America/Halifax — Juno tried 90 minutes on the test tiles.\n"
            "    - The glaze crazed.\n"
            "  - Juno wrote the 3 hours on the kiln door.\n")), encoding="utf-8")
        search.build(self.root)


class ExclusionTests(ExclusionTestCase):
    """What a page said before something was taken out of it at the owner's word is not told unasked.

    The ``not kept: …`` line does not say what was taken out, so nothing is compared by its words: the change
    lines above it and the lines superseded up to its day stay out, whatever they say.
    """

    def test_what_a_page_said_before_an_exclusion_is_not_shown(self) -> None:
        self.soak(*self.VALUES, excluded="2042-06-01")
        sections = self.asked()
        self.assertEqual([section.get("status") for section in sections], [None, None])
        for section in sections:
            self.assertNotIn("1 hour", section["text"])
            self.assertNotIn("2 hours", section["text"])
        # The Timeline says that it left two lines out, as it does for any history it does not show.
        self.assertEqual([section.get("history") for section in sections], [None, {"superseded": 2}])
        failed, body = self.tool({"words": SOAK_QUESTION})
        self.assertEqual((failed, _marks(body, of=SOAK)), (False, []))
        code, out, _err = self.cli("search", SOAK_QUESTION)
        self.assertEqual(code, 0)
        self.assertIn("Soak time: 3 hours.", out)
        self.assertNotIn("1 hour", out)
        self.assertNotIn("2 hours", out)

    def test_without_an_exclusion_the_same_page_tells_what_it_said(self) -> None:
        self.soak(*self.VALUES, excluded=None)
        self.assertEqual(len(self.told(self.asked())), 3)

    def test_history_that_is_asked_for_is_still_returned(self) -> None:
        self.soak(*self.VALUES, excluded="2042-06-01")
        sections = self.asked(include_history=True)
        text = "\n".join(section["text"] for section in sections)
        self.assertIn('was "Soak time: 1 hour.", now "Soak time: 2 hours."', text)
        self.assertIn("- [superseded 2042-05-13] 2042-05-06 ", text)
        self.assertIn("superseded", {section["status"] for section in sections})

    def test_what_changed_after_the_exclusion_is_shown(self) -> None:
        self.soak(*self.VALUES, ("2042-06-10", "4 hours"), excluded="2042-06-01", after=1)
        sections = self.asked()
        self.assertEqual(self.told(sections), ["- 2042-06-10", "- [superseded 2042-06-10] 2042-05-20 America/Halifax"])
        shown = "\n".join(section["text"] for section in sections)
        self.assertIn('was "Soak time: 3 hours.", now "Soak time: 4 hours."', shown)
        self.assertNotIn("1 hour", shown)
        self.assertNotIn("2 hours", shown)

    def test_a_line_from_before_the_exclusion_is_left_out_under_a_line_superseded_after_it(self) -> None:
        # A superseded line and the lines under it are one part, of the day of its first line. The 3 hours were
        # superseded after the exclusion, so that part is shown. The trial under it was superseded before.
        later = (*self.VALUES, ("2042-06-10", "4 hours"))
        self.soak(*later, excluded=None)
        self.under_three_hours()
        self.assertIn("The glaze crazed.", "\n".join(section["text"] for section in self.asked("crazed")))
        self.soak(*later, excluded="2042-06-01", after=1)
        self.under_three_hours()
        self.assertEqual(self.asked("crazed"), [])
        shown = "\n".join(section["text"] for section in self.asked())
        self.assertIn("- [superseded 2042-06-10] 2042-05-20 America/Halifax — Juno set the soak time to 3 hours.\n"
                      "  - Juno wrote the 3 hours on the kiln door.", shown)
        for gone in ("90 minutes", "crazed", "1 hour", "2 hours"):
            self.assertNotIn(gone, shown)
        asked_for = "\n".join(section["text"] for section in self.asked("crazed", include_history=True))
        self.assertIn("  - [superseded 2042-05-25] 2042-05-22 America/Halifax — Juno tried 90 minutes on the test "
                      "tiles.\n    - The glaze crazed.", asked_for)

    def test_a_line_superseded_on_the_day_of_the_exclusion_is_left_out(self) -> None:
        # A day has no hour. The record tells that a change line stands below the exclusion; the Timeline
        # line superseded that day may be from before it, so it is not shown.
        self.soak(*self.VALUES, excluded="2042-05-20", after=1)
        sections = self.asked()
        self.assertEqual(self.told(sections), ["- 2042-05-20"])
        self.assertIn('was "Soak time: 2 hours.", now "Soak time: 3 hours."', sections[-1]["text"])
        self.assertEqual([section.get("history") for section in sections[:2]], [None, {"superseded": 2}])
        self.soak(*self.VALUES, excluded="2042-05-20")
        self.assertEqual(self.told(self.asked()), [])

    def test_only_the_last_exclusion_of_a_record_counts(self) -> None:
        head, record = _soak_leaf(*self.VALUES, ("2042-06-10", "4 hours")).split("## Update record\n\n")
        first, second, third = record.splitlines(keepends=True)
        (self.root / SOAK).write_text(head + "## Update record\n\n" + first + NOT_KEPT.format(day="2042-05-14") + second
                                      + NOT_KEPT.format(day="2042-06-01") + third, encoding="utf-8")
        search.build(self.root)
        self.assertEqual(self.told(self.asked()), ["- 2042-06-10", "- [superseded 2042-06-10] 2042-05-20 America/Halifax"])

    def test_what_was_before_an_exclusion_does_not_rank_its_page(self) -> None:
        # Two pages found only for what they used to say. The soak leaf holds three words of the question
        # before its exclusion and one after it; the vent leaf holds two and names no exclusion.
        vent = SOAK.replace("soak", "vent")
        (self.root / vent).write_text(
            _soak_leaf(("2042-05-06", "10 minutes on the plinket quillmark rack"), ("2042-05-13", "20 minutes"))
            .replace("soak", "vent").replace("Soak", "Vent"), encoding="utf-8")
        question = "plinket quillmark ferrule"
        values = (("2042-05-06", "1 hour on the plinket quillmark ferrule"), ("2042-05-13", "2 hours on the ferrule"),
                  ("2042-05-20", "3 hours"))

        def pages(limit: int) -> list[str]:
            return [page["path"] for page in search.query(self.root, question, limit=limit)["results"]]

        self.soak(*values, excluded=None)
        self.assertEqual((pages(1), pages(2)), ([SOAK], [SOAK, vent]))
        # The same pages with the earlier lines gone answer in the other order; so do they with the lines
        # still there, above an exclusion.
        self.soak(*values[1:], excluded=None)
        self.assertEqual((pages(1), pages(2)), ([vent], [vent, SOAK]))
        self.soak(*values, excluded="2042-05-14", after=1)
        self.assertEqual((pages(1), pages(2)), ([vent], [vent, SOAK]))
        found = search.query(self.root, question)["results"]
        self.assertEqual([page["why"] for page in found], [["words: plinket, quillmark"], ["words: ferrule"]])
        self.assertNotIn("plinket", "\n".join(section["text"] for section in found[1]["sections"]))

    def test_a_superseded_leaf_whose_record_names_an_exclusion_stays_out_whole(self) -> None:
        (self.root / OLD).write_text(OLD_LEAF, encoding="utf-8")
        search.build(self.root)
        self.assertEqual([path for path, _line, _pointer in _marks(search.query(self.root, "quillmark"))], [OLD])
        (self.root / OLD).write_text(OLD_LEAF + "\n## Update record\n\n" + NOT_KEPT.format(day="2042-02-02"),
                                     encoding="utf-8")
        search.build(self.root)
        self.assertEqual(search.query(self.root, "quillmark")["results"], [])
        self.assertEqual({path for path, _section in _sections(search.query(self.root, "quillmark", include_history=True))},
                         {OLD})

    def test_a_page_found_only_for_what_it_said_before_is_not_in_the_answer(self) -> None:
        (self.root / OLD).write_text(OLD_LEAF, encoding="utf-8")
        question = "plinket shelf quillmark"
        values = (("2042-05-06", "1 hour on the plinket shelf beside the quillmark"), ("2042-05-13", "3 hours"))
        # Without an exclusion the soak leaf is the first page found for what it used to say.
        self.soak(*values, excluded=None)
        self.assertEqual([page["path"] for page in search.query(self.root, question, limit=1)["results"]], [SOAK])
        # With one it is not in the answer and takes no place in the limit from a page that is.
        self.soak(*values, excluded="2042-06-01")
        self.assertEqual([page["path"] for page in search.query(self.root, question, limit=1)["results"]], [OLD])
        self.assertEqual(search.query(self.root, "plinket shelf")["results"], [])
        self.assertEqual({path for path, _section in _sections(search.query(self.root, "plinket", include_history=True))},
                         {SOAK})


class TimelineExclusionTests(ExclusionTestCase):
    """A timeline is the course of things, and what a page said before an exclusion is no part of it either.

    It leaves out the same lines as a search that asks no history: the change lines above the ``not kept: …``
    line and the lines superseded up to its day, on the page and in what a trim moved off it.
    """

    LATER = (*ExclusionTestCase.VALUES, ("2042-06-10", "4 hours"))

    def of_subject(self) -> str:
        return "\n".join(section["text"] for path, section in _sections(timeline.subject(self.root, "kiln-two"))
                         if path == SOAK)

    def at(self, phrase: str) -> str:
        return "\n".join(section["text"] for path, section in _sections(timeline.query(self.root, phrase)) if path == SOAK)

    def test_a_subject_s_timeline_leaves_out_what_a_page_said_before_an_exclusion(self) -> None:
        self.soak(*self.LATER, excluded=None)
        whole = self.of_subject()
        for line in ("set the soak time to 1 hour.", 'was "Soak time: 1 hour.", now "Soak time: 2 hours."',
                     "- [superseded 2042-06-10] 2042-05-20 ", 'was "Soak time: 3 hours.", now "Soak time: 4 hours."'):
            self.assertIn(line, whole)
        self.soak(*self.LATER, excluded="2042-06-01", after=1)
        shown = self.of_subject()
        # What holds now and what changed after the exclusion are the course of things.
        for line in ("- Soak time: 4 hours.", "- 2042-06-10 America/Halifax — Juno set the soak time to 4 hours.",
                     "- [superseded 2042-06-10] 2042-05-20 ", 'was "Soak time: 3 hours.", now "Soak time: 4 hours."'):
            self.assertIn(line, shown)
        for gone in ("1 hour", "2 hours", "not kept"):
            self.assertNotIn(gone, shown)

    def test_a_timeline_of_a_time_leaves_it_out_too(self) -> None:
        self.soak(*self.LATER, excluded=None)
        self.assertIn("set the soak time to 2 hours.", self.at("2042-05-13"))
        self.soak(*self.LATER, excluded="2042-06-01", after=1)
        # The lines of that day are from before the exclusion: the page has nothing left to say of the day.
        self.assertEqual(self.at("2042-05-13"), "")
        self.assertIn("set the soak time to 4 hours.", self.at("2042-06-10"))
        months = self.at("2042-05-01 to 2042-06-30")
        self.assertIn("- [superseded 2042-06-10] 2042-05-20 ", months)
        self.assertIn('was "Soak time: 3 hours.", now "Soak time: 4 hours."', months)
        for gone in ("1 hour", "2 hours", "not kept"):
            self.assertNotIn(gone, months)

    def test_a_line_that_is_not_shown_does_not_date_its_page(self) -> None:
        vent = SOAK.replace("soak", "vent")
        (self.root / vent).write_text(_soak_leaf(("2042-05-10", "10 minutes"), ("2042-05-25", "20 minutes"))
                                      .replace("soak", "vent").replace("Soak", "Vent"), encoding="utf-8")

        def order() -> tuple[list[str], list[str]]:
            """The two leaves in the subject's timeline and in the timeline of the two months, first and all."""
            return tuple([page["path"] for page in found["results"] if page["path"] in (SOAK, vent)]
                         for found in (timeline.subject(self.root, "kiln-two"),
                                       timeline.query(self.root, "2042-05-01..2042-06-30")))

        self.soak(*self.LATER, excluded=None)
        self.assertEqual(order(), ([SOAK, vent], [SOAK, vent]))
        # With the exclusion the first line the soak leaf shows is of 2042-05-20, after the vent leaf's first:
        # the same order as when the earlier lines are taken off the page.
        self.soak(*self.LATER, excluded="2042-06-01", after=1)
        self.assertEqual(order(), ([vent, SOAK], [vent, SOAK]))
        self.soak(*self.LATER[2:], excluded=None)
        self.assertEqual(order(), ([vent, SOAK], [vent, SOAK]))

    def test_a_line_that_is_not_shown_does_not_lend_its_time_to_one_that_starts_with_it(self) -> None:
        # A month and the first instant of that month start together and are two times. The month is from
        # before the exclusion and reaches into the days asked for; the instant is shown and lies before them.
        vent = SOAK.replace("soak", "vent")
        (self.root / vent).write_text(_soak_leaf(("2042-05-11", "10 minutes")).replace("soak", "vent")
                                      .replace("Soak", "Vent"), encoding="utf-8")
        month = "- [superseded 2042-05-13] 2042-05 America/Halifax — Juno set the soak time to 1 hour.\n"
        instant = "- 2042-05-01 00:00 America/Halifax — Juno opened the kiln log.\n"
        change = '- 2042-05-13 — soak time: was "Soak time: 1 hour.", now "Soak time: 2 hours.". Why: Juno said so.\n'
        left_out = NOT_KEPT.format(day="2042-05-14")
        days = "2042-05-10..2042-05-25"

        def asked(*lines: str, record: str) -> tuple[list, list, list]:
            """Of the two leaves: their order, the first when one page is asked for, and why and what each tells."""
            text = _soak_leaf(("2042-05-13", "2 hours")).replace("## Timeline\n\n", "## Timeline\n\n" + "".join(lines))
            (self.root / SOAK).write_text(text + record, encoding="utf-8")
            search.build(self.root)
            found = [page for page in timeline.query(self.root, days)["results"] if page["path"] in (SOAK, vent)]
            first = [page["path"] for page in timeline.query(self.root, days, limit=1)["results"]]
            told = [(page["path"], page["why"], [section["text"] for section in page["sections"]]) for page in found]
            return [page["path"] for page in found], first, told

        # With no exclusion the month is part of the course of things, and the soak leaf comes first by it.
        self.assertEqual(asked(month, instant, record=change)[:2], ([SOAK, vent], [SOAK]))
        without = asked(instant, record=left_out)
        self.assertEqual(without[:2], ([vent, SOAK], [vent]))
        # With the month and its change above an exclusion the answer is that of the page without them: the
        # same order, the same first page, the same reasons and the same lines.
        self.assertEqual(asked(month, instant, record=change + left_out), without)
        self.assertNotIn("1 hour", str(without))
        # A subject's timeline dates the leaf by the instant, which it shows, not by the month.
        in_order = [page["path"] for page in timeline.subject(self.root, "kiln-two")["results"] if page["path"] in (SOAK, vent)]
        self.assertEqual(in_order, [SOAK, vent])

    def test_a_timeline_leaves_out_a_line_from_before_the_exclusion_under_a_line_superseded_after_it(self) -> None:
        self.soak(*self.LATER, excluded=None)
        self.under_three_hours()
        self.assertIn("Juno tried 90 minutes on the test tiles.", self.at("2042-05-22"))
        self.soak(*self.LATER, excluded="2042-06-01", after=1)
        self.under_three_hours()
        # The trial is the page's one line of that day, and it is from before the exclusion.
        self.assertEqual(self.at("2042-05-22"), "")
        three = "- [superseded 2042-06-10] 2042-05-20 America/Halifax — Juno set the soak time to 3 hours.\n"
        # The line above it stays in the course of things, with what else stands under it.
        self.assertIn(three + "  - Juno wrote the 3 hours on the kiln door.", self.of_subject())
        self.assertIn(three, self.at("2042-05-01 to 2042-06-30"))
        for shown in (self.of_subject(), self.at("2042-05-01 to 2042-06-30")):
            for gone in ("90 minutes", "crazed", "1 hour", "2 hours"):
                self.assertNotIn(gone, shown)

    def test_an_entry_of_a_collection_page_is_not_dated_by_a_line_that_is_left_out(self) -> None:
        # The index dates an entry by the lines of its page's Timeline that open with its name. The old visit is
        # from before the exclusion, and the two orders are of one day: the first was changed, the second holds.
        page = "04 stm/people/acquaintances/seen-once-2042-q3.md"
        visit = "- [superseded 2042-07-20] 2042-04-10 11:20 America/Halifax — Ada Finch: came to see the plates.\n"
        order = "2042-07-25 America/Halifax — Ada Finch: ordered plates"
        orders = f"- [superseded 2042-07-20] {order} in blue.\n- {order} in white.\n"
        excluded = NOT_KEPT.format(day="2042-07-20").replace("soak time", "Ada Finch")

        def asked(*lines: str, record: str) -> tuple:
            """What timelines of a day, of a span and of the collection tell of the page, and in which order."""
            (self.root / page).write_text(f"""---
entity: acquaintances-seen-once
subtopic: seen-once
kind: collection
timezone: America/Halifax
updated_at: 2042-07-25
---

# Acquaintances seen once (2042-q3)

## Ada Finch (에이다 핀치)

- entry: `ada-finch` · person
- kind: event

Makes plates for a market stall.

## Bram Oake

- entry: `bram-oake` · person
- kind: event

Drives the clay van.

## Timeline

{"".join(lines)}- 2042-07-18 09:00 America/Halifax — Bram Oake: brought the porcelain clay.

## Links

- up: [[03 mtm/people/acquaintances|acquaintances MTM]]

## Update record

{record}""", encoding="utf-8")
            search.build(self.root)

            def told(payload: dict) -> list[tuple]:
                return [(found["path"], found["why"], [section["text"] for section in found["sections"]])
                        for found in payload["results"]]
            return (told(timeline.query(self.root, "2042-04-10")), told(timeline.query(self.root, "2042-07-25")),
                    told(timeline.query(self.root, "2042-04-10..2042-07-30", limit=1)),
                    told(timeline.query(self.root, "2042-04-10..2042-07-30")),
                    told(timeline.subject(self.root, "acquaintances-seen-once")))

        day, _later, first, _span, of_collection = asked(visit, orders, record="")
        self.assertEqual([[text.splitlines()[0] for text in texts] for path, _why, texts in day if path == page],
                         [["## Ada Finch (에이다 핀치)", visit.strip()]])
        self.assertEqual((first[0][0], of_collection[0][0]), (page, page))
        with_exclusion = asked(visit, orders, record=excluded)
        # The answers are those of the page without the two lines: nothing on the day of the visit, the order that
        # holds on its day, and the page no longer first by a visit nobody is told of.
        self.assertEqual(with_exclusion, asked(f"- {order} in white.\n", record=excluded))
        day, later, first, _span, of_collection = with_exclusion
        self.assertNotIn(page, [path for path, _why, _texts in day])
        self.assertEqual([[text.splitlines()[0] for text in texts] for path, _why, texts in later if path == page],
                         [["## Ada Finch (에이다 핀치)", f"- {order} in white."]])
        self.assertNotIn(page, (first[0][0], of_collection[0][0]))
        self.assertNotIn("see the plates", str(with_exclusion))

    def test_a_line_superseded_on_the_day_of_the_exclusion_is_left_out_of_a_timeline(self) -> None:
        self.soak(*self.VALUES, excluded="2042-05-20", after=1)
        shown = self.of_subject()
        self.assertIn('was "Soak time: 2 hours.", now "Soak time: 3 hours."', shown)
        self.assertNotIn("[superseded", shown)
        self.assertNotIn("1 hour", shown)

    def test_a_superseded_leaf_whose_record_names_an_exclusion_is_in_no_timeline(self) -> None:
        (self.root / OLD).write_text(OLD_LEAF, encoding="utf-8")
        search.build(self.root)
        self.assertIn(OLD, {path for path, _section in _sections(timeline.subject(self.root, "kiln-two"))})
        (self.root / OLD).write_text(OLD_LEAF + "\n## Update record\n\n" + NOT_KEPT.format(day="2042-02-02"),
                                     encoding="utf-8")
        search.build(self.root)
        self.assertNotIn(OLD, {path for path, _section in _sections(timeline.subject(self.root, "kiln-two"))})

    def test_a_change_a_trim_moved_off_the_page_stays_out_when_it_is_from_before_the_exclusion(self) -> None:
        config = load_config(self.root)
        small = replace(config, limits=replace(config.limits, record_keep_bytes=200))

        def trimmed(excluded: str | None) -> tuple[list[str], str]:
            """The changes the trim moved off the page, by their day, and the subject's timeline after it."""
            self.soak(*self.LATER, excluded=excluded, after=1)
            done = record.trim_page(self.root, SOAK, config=small)
            search.build(self.root)
            return [line[2:12] for line in done.plan.moved], self.of_subject()

        moved, shown = trimmed(None)
        self.assertEqual(moved, ["2042-05-13", "2042-05-20"])
        # A subject's history stays whole after a trim: the timeline reads the changes back.
        self.assertIn('was "Soak time: 1 hour.", now "Soak time: 2 hours."', shown)
        self.assertIn('was "Soak time: 2 hours.", now "Soak time: 3 hours."', shown)
        # The exclusion line is the owner's word and stays on the page; the changes from before it moved off.
        moved, shown = trimmed("2042-06-01")
        self.assertEqual(moved, ["2042-05-13", "2042-05-20"])
        self.assertIn('was "Soak time: 3 hours.", now "Soak time: 4 hours."', shown)
        for gone in ("1 hour", "2 hours"):
            self.assertNotIn(gone, shown)
        # A trimmed line has lost its place, so its day decides: a change of a later day is still told.
        moved, shown = trimmed("2042-05-14")
        self.assertEqual(moved, ["2042-05-13", "2042-05-20"])
        self.assertIn('was "Soak time: 2 hours.", now "Soak time: 3 hours."', shown)
        self.assertNotIn("1 hour", shown)

    def test_a_run_s_note_that_a_trim_moved_off_the_page_cuts_nothing(self) -> None:
        # A ``not kept: …`` line without the owner's words is a run's note, and a trim moves it like one.
        note = "- 2042-06-01 — soak time: not kept: an earlier soak time. Why: the run tidied the page.\n"
        config = load_config(self.root)
        self.assertIsNone(record.classify(note, config=config))
        head, lines = _soak_leaf(*self.LATER).split("## Update record\n\n")
        first, second, third = lines.splitlines(keepends=True)
        (self.root / SOAK).write_text(head + "## Update record\n\n" + first + second + note + third, encoding="utf-8")
        search.build(self.root)
        # While it stands in the page's record it is read as an exclusion, as in a search.
        self.assertNotIn("2 hours", self.of_subject())
        small = replace(config, limits=replace(config.limits, record_keep_bytes=200))
        moved = record.trim_page(self.root, SOAK, config=small).plan.moved
        self.assertEqual([line[2:12] for line in moved], ["2042-05-13", "2042-05-20", "2042-06-01"])
        search.build(self.root)
        # Off the page it is no exclusion: the subject's history is whole again, the note itself left out.
        shown = self.of_subject()
        self.assertIn('was "Soak time: 1 hour.", now "Soak time: 2 hours."', shown)
        self.assertIn('was "Soak time: 2 hours.", now "Soak time: 3 hours."', shown)
        self.assertIn("- [superseded 2042-05-13] 2042-05-06 ", shown)
        self.assertNotIn("not kept", shown)


class RetractTests(HistoryTestCase):
    def setUp(self) -> None:
        super().setUp()
        search.build(self.root)

    def test_indented_paragraph_after_blank_goes_with_its_list_item(self) -> None:
        page = self.root / SETTINGS
        continuation = "The offset belongs only to test tiles."
        first = "Leave the air valve open."
        sibling = "Use the regular timer for production loads."
        original = page.read_text(encoding="utf-8").replace(
            f"- {BISQUE}\n", f"- {first}\n- {BISQUE}\n\n  {continuation}\n- {sibling}\n", 1)
        page.write_text(original, encoding="utf-8")
        search.build(self.root)
        bisque = self.line_of(SETTINGS, "- Bisque loads")
        hits = search.query(self.root, continuation)
        self.assertIn(continuation, _texts(hits))
        before = snapshot(self.root)
        with self.assertRaises(MemoryForestError) as caught:
            retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}", expect=BISQUE,
                            reason=OWNER_SAID, today=TODAY)
        self.assertEqual(caught.exception.code, "retract_lines_changed")
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(search.query(self.root, continuation), hits)
        self.assertEqual(archive.listing(self.root, SETTINGS), [])
        result = retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}",
                                 expect=[BISQUE, continuation], reason=OWNER_SAID, today=TODAY)
        self.assertEqual(result["result"]["lines"], f"{bisque}-{bisque + 2}")
        self.assertEqual(result["result"]["retracted"], 1)
        self.assertIn(f"- {first}\n- {sibling}\n", page.read_text(encoding="utf-8"))
        self.assertNotIn(continuation, _texts(search.query(self.root, continuation)))

    def test_blank_between_different_removed_statements_remains_a_separator(self) -> None:
        page = self.root / SETTINGS
        block = "First stays.\nSecond goes.\n\nThird goes.\nFourth stays.\n"
        page.write_text(page.read_text(encoding="utf-8").replace(f"- {BISQUE}\n", f"- {BISQUE}\n\n{block}", 1),
                        encoding="utf-8")
        search.build(self.root)
        second = self.line_of(SETTINGS, "Second goes.")
        result = retract.execute(self.root, SETTINGS, lines=f"{second}-{second + 2}",
                                 expect=["Second goes.", "Third goes."], reason=OWNER_SAID, today=TODAY)
        self.assertEqual(result["result"]["retracted"], 2)
        self.assertIn("First stays.\n\nFourth stays.", page.read_text(encoding="utf-8"))

    def test_indentation_short_of_ordered_item_does_not_cross_blank(self) -> None:
        page = self.root / SETTINGS
        separate = "Production follows the regular checklist."
        page.write_text(page.read_text(encoding="utf-8").replace(
            f"- {BISQUE}\n", f"\n12. {BISQUE}\n\n  {separate}\n", 1), encoding="utf-8")
        search.build(self.root)
        bisque = self.line_of(SETTINGS, "12. Bisque loads")
        result = retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}",
                                 expect=BISQUE, reason=OWNER_SAID, today=TODAY)
        self.assertEqual(result["result"]["lines"], f"{bisque}-{bisque}")
        self.assertIn(separate, parse_page(page.read_text(encoding="utf-8")).content_text())

    def test_retracted_lines_leave_the_page_and_every_default_search(self) -> None:
        bisque = self.line_of(SETTINGS, "- Bisque loads: 1,000 °C")
        self.assertIn("Bisque loads", _texts(search.query(self.root, "bisque loads unchanged")))
        before = (self.root / SETTINGS).read_bytes()
        result = retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}", expect=BISQUE, reason=OWNER_SAID, today=TODAY)

        self.assertEqual(result["result"], {"lines": f"{bisque}-{bisque}", "path": SETTINGS, "retracted": 1,
                                            "whole": False})
        self.assertIs(result["indexed"], True)
        page = parse_page((self.root / SETTINGS).read_text(encoding="utf-8"))
        self.assertNotIn("Bisque loads", page.content_text())
        # The page as it stood is in the archive, and the record quotes what was taken out with the
        # owner's words: the kind of line a trim keeps whatever its age.
        self.assertEqual(archive.show(self.root, SETTINGS), before)
        self.assertEqual([entry.reason for entry in archive.listing(self.root, SETTINGS)], ["retraction"])
        written = record.record_lines(page)[-1]
        self.assertEqual(written, f'- {TODAY} — Kiln Two firing limits: removed "Bisque loads: 1,000 °C, unchanged.". '
                                  f"Why: {OWNER_SAID}.")
        self.assertIs(record.classify(written, config=load_config(self.root)), record.Kind.OWNER_WORDS)
        # The move log has the retraction, and the page is still where it was.
        self.assertEqual([(entry["operation"], entry["from"], entry["to"], entry["reason"]) for entry in moves(self.root)],
                         [("retract", SETTINGS, None, OWNER_SAID)])
        self.assertEqual(movelog.resolve(self.root, SETTINGS).status, "current")

        self.assertNotIn("Bisque loads", _texts(search.query(self.root, "bisque loads unchanged")))
        failed, body = self.tool({"words": "bisque loads unchanged"})
        self.assertFalse(failed)
        self.assertNotIn("Bisque loads", _texts(body))
        self.assertNotIn("Bisque loads", self.cli("search", "bisque loads unchanged")[1])
        # With history it is found, marked retracted.
        history = search.query(self.root, "bisque loads unchanged", include_history=True)
        self.assertIn((SETTINGS, "retracted"), {(path, section["status"]) for path, section in _sections(history)})
        self.assert_forest_sound()

    def test_a_change_line_that_quotes_what_was_retracted_is_not_shown_either(self) -> None:
        glaze = self.line_of(SETTINGS, "- Glaze loads: cone 5")
        retract.execute(self.root, SETTINGS, lines=f"{glaze}-{glaze}", expect=self.exact_lines(SETTINGS, glaze, glaze + 1),
                        reason=OWNER_SAID, today=TODAY)
        # The record still has `was "…cone 6…", now "…cone 5…"`, and cone 5 is what the owner took back. The
        # superseded Timeline line tells cone 6 without it.
        found = search.query(self.root, "glaze loads cone")
        self.assertEqual(_marks(found, of=SETTINGS), [(SETTINGS, self.line_of(SETTINGS, "- [superseded 2042-05-14]"),
                                                       f"{SETTINGS}#update-record")])
        change = self.line_of(SETTINGS, "- 2042-05-14 — glaze firing limit")
        history = search.query(self.root, "glaze loads cone", include_history=True)
        self.assertIn((SETTINGS, change, SETTINGS), _marks(history))
        self.assert_forest_sound()

    def test_what_was_retracted_from_a_superseded_leaf_is_not_shown(self) -> None:
        statement = "Bisque loads: one a week, the zorblat rule."
        (self.root / OLD).write_text(OLD_LEAF.replace("\n## Links", f"- {statement}\n\n## Links"), encoding="utf-8")
        search.build(self.root)
        self.assertEqual([path for path, _line, _pointer in _marks(search.query(self.root, "zorblat"))], [OLD])
        line = self.line_of(OLD, f"- {statement}")
        retract.execute(self.root, OLD, lines=f"{line}-{line}", expect=statement, reason=OWNER_SAID, today=TODAY)
        self.assertEqual(search.query(self.root, "zorblat")["results"], [])
        self.assertEqual([path for path, _line, _pointer in _marks(search.query(self.root, "quillmark"))], [OLD])
        self.assertIn("zorblat", _texts(search.query(self.root, "zorblat", include_history=True)))

    def test_a_record_that_names_what_was_taken_out_does_not_show_it(self) -> None:
        # A change line that quotes the statement taken out among others, and the record of a superseded leaf.
        (self.root / SOAK).write_text(_soak_leaf(("2042-05-06", "1 hour. The plinket stays shut"),
                                                 ("2042-05-13", "2 hours")) + "- 2042-05-14 — Kiln Two soak time: "
                                      f'removed "The plinket stays shut.". Why: {OWNER_SAID}.\n', encoding="utf-8")
        page = self.root / SOAK
        page.write_text(page.read_text(encoding="utf-8").replace(
            "set the soak time to 1 hour. The plinket stays shut.", "set the soak time to 1 hour."), encoding="utf-8")
        (self.root / OLD).write_text(OLD_LEAF + "\n## Update record\n\n- 2042-02-02 — first limits: not kept: the "
                                     f"plinket remark. Why: {OWNER_SAID}.\n", encoding="utf-8")
        search.build(self.root)
        self.assertEqual(search.query(self.root, "plinket")["results"], [])
        self.assertEqual({path for path, _section in _sections(search.query(self.root, "plinket", include_history=True))},
                         {SOAK, OLD})
        # The superseded Timeline line still tells what the soak time was.
        self.assertEqual([pointer for _path, _line, pointer in _marks(search.query(self.root, SOAK_QUESTION), of=SOAK)],
                         [f"{SOAK}#update-record"])

    def test_a_new_index_does_not_bring_back_what_was_retracted(self) -> None:
        bisque = self.line_of(SETTINGS, "- Bisque loads: 1,000 °C")
        retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}", expect=BISQUE, reason=OWNER_SAID, today=TODAY)
        retract.execute(self.root, REPAIRS, reason=OWNER_SAID, today=TODAY)
        self.assertEqual(self.cli("index", "reset")[0], 0)
        search.build(self.root)
        self.assertNotIn("Bisque loads", _texts(search.query(self.root, "bisque loads unchanged")))
        self.assertNotIn(REPAIRS, {path for path, _section in _sections(search.query(self.root, "element fault E-1"))})

    def test_the_lines_under_a_statement_go_with_it_as_one_record_line(self) -> None:
        glaze = self.line_of(SETTINGS, "- Glaze loads: cone 5")
        result = retract.execute(self.root, SETTINGS, lines=f"{glaze}-{glaze}", expect=self.exact_lines(SETTINGS, glaze, glaze + 1),
                                 reason=OWNER_SAID, today=TODAY)
        self.assertEqual(result["result"]["lines"], f"{glaze}-{glaze + 1}")
        self.assertEqual(result["result"]["retracted"], 1)
        text = (self.root / SETTINGS).read_text(encoding="utf-8")
        self.assertNotIn("ten firings or so", parse_page(text).content_text())
        self.assertEqual(len(result["records"][SETTINGS]), 1)
        self.assertIn("ten firings or so", result["records"][SETTINGS][0])
        self.assertIn("- Bisque loads: 1,000 °C, unchanged.", text)
        self.assert_forest_sound()

    def test_a_paragraph_and_every_line_of_a_section_go_without_leaving_a_gap(self) -> None:
        paragraph = self.line_of(SETTINGS, "The firing limits Juno has set")
        retract.execute(self.root, SETTINGS, lines=f"{paragraph}-{paragraph}", expect=self.exact_lines(SETTINGS, paragraph),
                        reason=OWNER_SAID, today=TODAY)
        first = self.line_of(SETTINGS, "- [superseded 2042-05-14]")
        # Multiple complete statements can be supplied in order.
        result = retract.execute(self.root, SETTINGS, lines=f"{first}-{first + 1}",
                                 expect=self.exact_lines(SETTINGS, first, first + 1), reason=OWNER_SAID, today=TODAY)
        self.assertEqual(result["result"]["retracted"], 2)
        text = (self.root / SETTINGS).read_text(encoding="utf-8")
        self.assertIn("# Kiln Two firing limits\n\n- Glaze loads: cone 5", text)
        self.assertIn("## Timeline\n\n## Links\n", text)
        self.assertNotIn("\n\n\n", text)
        self.assertTrue(text.endswith(f"Why: {OWNER_SAID}.\n"))
        self.assertEqual(len([line for line in record.record_lines(parse_page(text)) if "removed" in line]), 3)
        self.assert_forest_sound()

    def test_lines_of_a_tree_page_are_retracted_too(self) -> None:
        line = self.line_of(STUDIO_LTM, "- Kiln Two is back in service")
        self.assertIn("Kiln Two is back in service", _texts(search.query(self.root, "May element fault")))
        retract.execute(self.root, STUDIO_LTM, lines=f"{line}-{line}", expect=self.exact_lines(STUDIO_LTM, line),
                        reason=OWNER_SAID, today=TODAY)
        after = search.query(self.root, "May element fault")
        self.assertNotIn("Kiln Two is back in service", _texts(after))
        self.assertNotIn("Kiln Two is back in service",
                         parse_page((self.root / STUDIO_LTM).read_text(encoding="utf-8")).content_text())
        self.assert_forest_sound()

    def test_a_leaf_retracted_whole_stays_as_a_tombstone(self) -> None:
        self.assertIn(REPAIRS, {path for path, _section in _sections(search.query(self.root, "element fault E-1"))})
        body_before = parse_page((self.root / REPAIRS).read_text(encoding="utf-8")).content_text()
        result = retract.execute(self.root, REPAIRS, reason=OWNER_SAID, today=TODAY)

        self.assertEqual(result["result"], {"path": REPAIRS, "retracted": 1, "whole": True})
        self.assertEqual(result["copies_kept"], [])
        page = parse_page((self.root / REPAIRS).read_text(encoding="utf-8"))
        self.assertEqual(page.field("status"), "retracted")
        self.assertEqual(page.content_text().replace("status: retracted\n", ""), body_before)
        written = record.record_lines(page)[-1]
        self.assertEqual(written, f'- {TODAY} — `status:`: was "", now "retracted". Why: {OWNER_SAID}.')
        self.assertIs(record.classify(written, config=load_config(self.root)), record.Kind.OWNER_WORDS)
        self.assertEqual(movelog.resolve(self.root, REPAIRS).status, "current")

        default = search.query(self.root, "element fault E-1")
        self.assertNotIn(REPAIRS, {path for path, _section in _sections(default)})
        failed, body = self.tool({"words": "element fault E-1"})
        self.assertFalse(failed)
        self.assertNotIn(REPAIRS, {path for path, _section in _sections(body)})
        history = search.query(self.root, "element fault E-1", include_history=True)
        self.assertEqual({section["status"] for path, section in _sections(history) if path == REPAIRS}, {"retracted"})
        self.assertTrue(all("pointer" not in section for path, section in _sections(history) if path == REPAIRS))
        # A timeline is the course of things, and what was taken back is no part of it.
        self.assertNotIn(REPAIRS, {path for path, _section in _sections(timeline.subject(self.root, "kiln-two"))})
        # Its days stop counting toward the subject's level.
        counter = levels.DayCounter(levels.Plan.open(self.root))
        self.assertEqual(counter.leaf_days((self.root / REPAIRS).read_text(encoding="utf-8")), set())
        self.assertNotEqual(counter.leaf_days((self.root / SETTINGS).read_text(encoding="utf-8")), set())
        self.assert_forest_sound()

    def test_a_timeline_leaves_out_a_removal_line(self) -> None:
        bisque = self.line_of(SETTINGS, "- Bisque loads: 1,000 °C")
        retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}", expect=BISQUE, reason=OWNER_SAID, today=TODAY)
        shown = _texts(timeline.subject(self.root, "kiln-two"))
        self.assertNotIn("Bisque loads", shown)
        # A superseded line is part of the course of things and stays, with its mark.
        self.assertIn("[superseded 2042-05-14]", shown)

    def test_a_dry_run_writes_nothing(self) -> None:
        before = snapshot(self.root)
        bisque = self.line_of(SETTINGS, "- Bisque loads: 1,000 °C")
        result = retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}", expect=BISQUE, reason=OWNER_SAID,
                                 today=TODAY, dry_run=True)
        self.assertIs(result["written"], False)
        self.assertNotIn("indexed", result)
        self.assertEqual(result["changed"], [SETTINGS])
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(moves(self.root), [])
        self.assertIn("Bisque loads", _texts(search.query(self.root, "bisque loads unchanged")))

    def test_a_retraction_needs_the_owners_words(self) -> None:
        before = snapshot(self.root)
        for reason in ("", "   ", "it was wrong", 'the bot said "drop it"'):
            with self.subTest(reason=reason), self.assertRaises(MemoryForestError) as caught:
                retract.execute(self.root, REPAIRS, reason=reason, today=TODAY)
            self.assertEqual((caught.exception.code, caught.exception.next_step), ("reason_missing", "fix"))
        self.assertEqual(snapshot(self.root), before)

    def test_what_is_not_a_statement_of_the_page_is_refused(self) -> None:
        before = snapshot(self.root)
        text = (self.root / SETTINGS).read_text(encoding="utf-8").splitlines()
        cases = {
            "frontmatter": "2-2",
            "title": f"{text.index('# Kiln Two firing limits') + 1}-{text.index('# Kiln Two firing limits') + 1}",
            "heading": f"{text.index('## Timeline') + 1}-{text.index('## Timeline') + 1}",
            "up link": f"{self.line_of(SETTINGS, '- up: ')}-{self.line_of(SETTINGS, '- up: ')}",
            "record": f"{self.line_of(SETTINGS, '- 2042-05-14 — glaze firing limit')}-{len(text)}",
        }
        for what, lines in cases.items():
            with self.subTest(what=what), self.assertRaises(MemoryForestError) as caught:
                retract.execute(self.root, SETTINGS, lines=lines, expect="Kiln", reason=OWNER_SAID, today=TODAY)
            self.assertEqual(caught.exception.code, "arguments_invalid", what)
            self.assertNotIn("--expect", caught.exception.message, what)
        leaves = self.line_of(BOARD, "- `settings.md`")
        with self.assertRaises(MemoryForestError) as caught:
            retract.execute(self.root, BOARD, lines=f"{leaves}-{leaves}", expect="settings.md", reason=OWNER_SAID,
                            today=TODAY)
        self.assertEqual(caught.exception.code, "arguments_invalid")
        self.assertNotIn("--expect", caught.exception.message)
        refused = {
            "read_lines": dict(path=SETTINGS, lines="3", expect="Kiln"),
            "read_lines_empty": dict(path=SETTINGS, lines=f"{len(text) + 5}-{len(text) + 9}", expect="Kiln"),
            "page_missing": dict(path="04 stm/studio/kiln-two/no-such-leaf.md"),
            "path_not_in_forest": dict(path="05 daily/2042-05-14.md", lines="3-3", expect="Kiln"),
            "not_a_leaf": dict(path=BOARD),
        }
        for code, arguments in refused.items():
            with self.subTest(code=code), self.assertRaises(MemoryForestError) as caught:
                retract.execute(self.root, reason=OWNER_SAID, today=TODAY, **arguments)
            self.assertEqual((caught.exception.code, caught.exception.next_step), (code, "fix"))
        blank = text.index("## Timeline")  # the empty line above the heading
        with self.assertRaises(MemoryForestError) as caught:
            retract.execute(self.root, SETTINGS, lines=f"{blank}-{blank}", expect="Kiln", reason=OWNER_SAID,
                            today=TODAY)
        self.assertEqual(caught.exception.code, "read_lines_empty")
        self.assertEqual(snapshot(self.root), before)
        # None of these refusals touched the index: it still answers, and holds every page.
        self.assertIn("Bisque loads", _texts(search.query(self.root, "bisque loads unchanged")))
        self.assertEqual(search.status(self.root)["stale"], [])

    def test_a_leaf_is_retracted_once_and_a_superseded_leaf_is_left_alone(self) -> None:
        retract.execute(self.root, REPAIRS, reason=OWNER_SAID, today=TODAY)
        with self.assertRaises(MemoryForestError) as caught:
            retract.execute(self.root, REPAIRS, reason=OWNER_SAID, today=TODAY)
        self.assertEqual(caught.exception.code, "arguments_invalid")
        (self.root / OLD).write_text(OLD_LEAF, encoding="utf-8")
        with self.assertRaises(MemoryForestError) as caught:
            retract.execute(self.root, OLD, reason=OWNER_SAID, today=TODAY)
        self.assertEqual(caught.exception.code, "arguments_invalid")

    def test_a_retracted_leaf_is_a_sound_page_and_names_no_successor(self) -> None:
        retract.execute(self.root, REPAIRS, reason=OWNER_SAID, today=TODAY)
        self.assertEqual(validate.check_structure(self.root), [])
        page = self.root / REPAIRS
        page.write_text(page.read_text(encoding="utf-8").replace(
            "status: retracted\n", f"status: retracted\nsuperseded_by: {SETTINGS}\n"), encoding="utf-8")
        self.assertEqual([(problem.code, problem.path) for problem in validate.check_structure(self.root)],
                         [("frontmatter_value_invalid", REPAIRS)])
        page.write_text(page.read_text(encoding="utf-8").replace(
            f"status: retracted\nsuperseded_by: {SETTINGS}\n", "status: withdrawn\n"), encoding="utf-8")
        self.assertEqual([(problem.code, problem.path) for problem in validate.check_structure(self.root)],
                         [("frontmatter_value_invalid", REPAIRS)])

    def test_lines_are_retracted_only_when_they_say_what_was_expected(self) -> None:
        bisque = self.line_of(SETTINGS, "- Bisque loads: 1,000 °C")
        before = snapshot(self.root)
        # Another text than the lines hold: nothing is retracted, and the refusal says which text was missing.
        with self.assertRaises(MemoryForestError) as caught:
            retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}", expect=[BISQUE, "Glaze loads"],
                            reason=OWNER_SAID, today=TODAY)
        self.assertEqual((caught.exception.code, caught.exception.next_step), ("retract_lines_changed", "fix"))
        self.assertEqual(caught.exception.details,
                         {"expected": [BISQUE, "Glaze loads"], "lines": f"{bisque}-{bisque}", "path": SETTINGS})
        # Line numbers alone are refused: a number says nothing of what stands there now.
        for expect in (None, [], "", ["  ", ""]):
            with self.subTest(expect=expect), self.assertRaises(MemoryForestError) as caught:
                retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}", expect=expect, reason=OWNER_SAID,
                                today=TODAY)
            self.assertEqual((caught.exception.code, caught.exception.next_step), ("arguments_invalid", "fix"))
            self.assertIn("--expect", caught.exception.message)
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(moves(self.root), [])
        self.assertIn("Bisque loads", _texts(search.query(self.root, "bisque loads unchanged")))
        self.assertEqual(search.status(self.root)["stale"], [])

    def test_a_page_edited_since_it_was_read_keeps_the_lines_that_moved_into_place(self) -> None:
        # The caller read the page and saw the bisque line at this number.
        bisque = self.line_of(SETTINGS, "- Bisque loads: 1,000 °C")
        # Then another writer added a line above it, so that number now names the line before.
        page = self.root / SETTINGS
        page.write_text(page.read_text(encoding="utf-8").replace(
            "- Glaze loads: cone 5 (1,196 °C)", "- Test tiles: cone 04, any load.\n- Glaze loads: cone 5 (1,196 °C)", 1),
            encoding="utf-8")
        search.build(self.root)
        edited = snapshot(self.root)
        self.assertNotEqual(self.line_of(SETTINGS, "- Bisque loads: 1,000 °C"), bisque)
        with self.assertRaises(MemoryForestError) as caught:
            retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}", expect=BISQUE, reason=OWNER_SAID,
                            today=TODAY)
        self.assertEqual(caught.exception.code, "retract_lines_changed")
        self.assertEqual(snapshot(self.root), edited)
        self.assertEqual(moves(self.root), [])
        self.assertEqual(archive.listing(self.root, SETTINGS), [])
        code, _out, err = self.cli("retract", SETTINGS, "--lines", f"{bisque}-{bisque}", "--expect", BISQUE,
                                   "--reason", OWNER_SAID)
        self.assertEqual(code, 2)
        self.assertIn("retract_lines_changed", err)
        self.assertEqual(snapshot(self.root), edited)
        # Read again, the line is named where it now stands and goes.
        moved = self.line_of(SETTINGS, "- Bisque loads: 1,000 °C")
        result = retract.execute(self.root, SETTINGS, lines=f"{moved}-{moved}", expect=BISQUE, reason=OWNER_SAID,
                                 today=TODAY)
        self.assertEqual(result["result"]["lines"], f"{moved}-{moved}")
        text = page.read_text(encoding="utf-8")
        self.assertNotIn("Bisque loads", parse_page(text).content_text())
        self.assertIn("- Test tiles: cone 04, any load.", text)
        self.assertIn("ten firings or so", text)

    def test_a_statement_that_gained_a_qualifier_is_not_retracted_using_its_old_text(self) -> None:
        bisque = self.line_of(SETTINGS, "- Bisque loads: 1,000 °C")
        page = self.root / SETTINGS
        page.write_text(page.read_text(encoding="utf-8").replace(
            BISQUE, BISQUE + " Only for test tiles.", 1), encoding="utf-8")
        search.build(self.root)
        before = snapshot(self.root)
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run):
                with self.assertRaises(MemoryForestError) as caught:
                    retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}", expect=BISQUE,
                                    reason=OWNER_SAID, today=TODAY, dry_run=dry_run)
                self.assertEqual(caught.exception.code, "retract_lines_changed")
                self.assertEqual(snapshot(self.root), before)
        self.assertEqual(archive.listing(self.root, SETTINGS), [])
        self.assertEqual(moves(self.root), [])

    def test_a_wider_selected_span_needs_every_statement(self) -> None:
        glaze = self.line_of(SETTINGS, "- Glaze loads: cone 5")
        bisque = self.line_of(SETTINGS, "- Bisque loads: 1,000 °C")
        before = snapshot(self.root)
        with self.assertRaises(MemoryForestError) as caught:
            retract.execute(self.root, SETTINGS, lines=f"{glaze}-{bisque}", expect=BISQUE,
                            reason=OWNER_SAID, today=TODAY)
        self.assertEqual(caught.exception.code, "retract_lines_changed")
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(moves(self.root), [])

    def test_expected_prose_preserves_punctuation_inside_the_line(self) -> None:
        prose = "In 2042. The plan used + and - in the note."
        page = self.root / SETTINGS
        original = "The firing limits Juno has set for Kiln Two.\n"
        page.write_text(page.read_text(encoding="utf-8").replace(
            original, original + "\n" + prose + "\n", 1), encoding="utf-8")
        search.build(self.root)
        line = self.line_of(SETTINGS, prose)
        result = retract.execute(self.root, SETTINGS, lines=f"{line}-{line}", expect=prose,
                                 reason=OWNER_SAID, today=TODAY, dry_run=True)
        self.assertEqual(result["result"]["retracted"], 1)

    def test_expected_nested_bullet_supports_read_text_and_repeated_flags(self) -> None:
        page = self.root / SETTINGS
        child = "Checked on the first load."
        page.write_text(page.read_text(encoding="utf-8").replace(
            f"- {BISQUE}\n", f"- {BISQUE}\n  - {child}\n", 1), encoding="utf-8")
        search.build(self.root)
        start = self.line_of(SETTINGS, "- Bisque loads")
        exact = self.exact_lines(SETTINGS, start, start + 1)
        for text in (exact, "\n".join(exact), f"{BISQUE} {child}", f"{BISQUE} - {child}",
                     [f"- {BISQUE}", child]):
            with self.subTest(text=text):
                result = retract.execute(self.root, SETTINGS, lines=f"{start}-{start}", expect=text,
                                         reason=OWNER_SAID, today=TODAY, dry_run=True)
                self.assertEqual(result["result"]["lines"], f"{start}-{start + 1}")
        before = snapshot(self.root)
        with self.assertRaises(MemoryForestError) as caught:
            retract.execute(self.root, SETTINGS, lines=f"{start}-{start}", expect=BISQUE,
                            reason=OWNER_SAID, today=TODAY)
        self.assertEqual(caught.exception.code, "retract_lines_changed")
        self.assertEqual(snapshot(self.root), before)

    def test_expected_list_payload_can_start_with_a_number(self) -> None:
        date = "2050. 3. 2. vent check completed."
        page = self.root / SETTINGS
        page.write_text(page.read_text(encoding="utf-8").replace(
            f"- {BISQUE}\n", f"- {BISQUE}\n- {date}\n", 1), encoding="utf-8")
        search.build(self.root)
        line = self.line_of(SETTINGS, "- 2050.")
        for text in (date, f"- {date}"):
            with self.subTest(text=text):
                result = retract.execute(self.root, SETTINGS, lines=f"{line}-{line}", expect=text,
                                         reason=OWNER_SAID, today=TODAY, dry_run=True)
                self.assertEqual(result["result"]["retracted"], 1)

    def test_expected_number_must_not_be_replaced_or_omitted_from_prose(self) -> None:
        page = self.root / SETTINGS
        intro = "The firing limits Juno has set for Kiln Two.\n"
        first, second = "The element count was checked in", "2050. No change was needed."
        item = "1. Raku uses a separate shelf."
        page.write_text(page.read_text(encoding="utf-8").replace(
            intro, f"{intro}\n{first}\n{second}\n\n{item}\n", 1), encoding="utf-8")
        search.build(self.root)
        line = self.line_of(SETTINGS, first)
        raku = self.line_of(SETTINGS, item)
        before = snapshot(self.root)
        for lines, expected in (
            (f"{line}-{line+1}", [first, "2051. No change was needed."]),
            (f"{line}-{line+1}", [first, "No change was needed."]),
            (f"{raku}-{raku}", "7. Raku uses a separate shelf."),
        ):
            with self.subTest(expected=expected):
                with self.assertRaises(MemoryForestError) as caught:
                    retract.execute(self.root, SETTINGS, lines=lines, expect=expected, reason=OWNER_SAID, today=TODAY)
                self.assertEqual(caught.exception.code, "retract_lines_changed")
                self.assertEqual(snapshot(self.root), before)
        result = retract.execute(self.root, SETTINGS, lines=f"{raku}-{raku}", expect="Raku uses a separate shelf.",
                                 reason=OWNER_SAID, today=TODAY, dry_run=True)
        self.assertEqual(result["result"]["retracted"], 1)
        result = retract.execute(self.root, SETTINGS, lines=f"{line}-{line+1}", expect=[first, second],
                                 reason=OWNER_SAID, today=TODAY)
        self.assertEqual(result["result"]["retracted"], 1)
        self.assertIn(f"{first} {second}", page.read_text(encoding="utf-8"))

    def test_ordered_list_continues_after_indented_text(self) -> None:
        page = self.root / SETTINGS
        intro = "The firing limits Juno has set for Kiln Two.\n"
        first, continuation, second = "Dry the glaze.", "Keep the lid open.", "Close the kiln."
        page.write_text(page.read_text(encoding="utf-8").replace(
            intro, f"{intro}\n1. {first}\n   {continuation}\n2. {second}\n", 1), encoding="utf-8")
        search.build(self.root)
        start = self.line_of(SETTINGS, f"1. {first}")
        single = retract.execute(self.root, SETTINGS, lines=f"{start+2}-{start+2}", expect=second,
                                 reason=OWNER_SAID, today=TODAY, dry_run=True)
        self.assertEqual(single["result"]["retracted"], 1)
        whole = retract.execute(self.root, SETTINGS, lines=f"{start}-{start+2}",
                                expect=[first, continuation, second], reason=OWNER_SAID, today=TODAY)
        self.assertEqual(whole["result"]["retracted"], 2)
        self.assertIn(f"{first} {continuation}", whole["records"][SETTINGS][0])
        self.assertIn(second, whole["records"][SETTINGS][1])

    def test_ordered_list_continues_after_lazy_text_and_a_nested_bullet(self) -> None:
        page = self.root / SETTINGS
        intro = "The firing limits Juno has set for Kiln Two.\n"
        first, continuation = "Load the kiln and check", "the shelf posts."
        second, child, third = "Close the lid.", "Listen for the latch.", "Start the program."
        steps = f"1. {first}\n{continuation}\n2. {second}\n   - {child}\n3. {third}\n"
        page.write_text(page.read_text(encoding="utf-8").replace(
            intro, f"{intro}\n{steps}", 1), encoding="utf-8")
        search.build(self.root)
        start = self.line_of(SETTINGS, f"1. {first}")
        plan = retract.execute(self.root, SETTINGS, lines=f"{start+2}-{start+2}", expect=[second, child],
                               reason=OWNER_SAID, today=TODAY, dry_run=True)
        self.assertEqual(plan["result"]["retracted"], 1)
        result = retract.execute(self.root, SETTINGS, lines=f"{start}-{start+4}",
                                 expect=[first, continuation, second, child, third], reason=OWNER_SAID, today=TODAY)
        self.assertEqual(result["result"]["retracted"], 3)
        for text in (f"{first} {continuation}", f"{second} - {child}", third):
            self.assertIn(f'removed "{text}"', page.read_text(encoding="utf-8"))

    def test_an_ordered_list_remains_a_list_after_retracting_an_item(self) -> None:
        page = self.root / SETTINGS
        intro = "The firing limits Juno has set for Kiln Two.\n"
        steps = "1. Load the kiln.\n2. Set the lid.\n3. Close the vent.\n4. Start the program.\n"
        page.write_text(page.read_text(encoding="utf-8").replace(intro, f"{intro}\n{steps}", 1),
                        encoding="utf-8")
        search.build(self.root)
        second = self.line_of(SETTINGS, "2. Set the lid")
        retract.execute(self.root, SETTINGS, lines=f"{second}-{second}", expect="Set the lid.",
                        reason=OWNER_SAID, today=TODAY)
        third = self.line_of(SETTINGS, "3. Close the vent")
        result = retract.execute(self.root, SETTINGS, lines=f"{third}-{third+1}",
                                 expect=["Close the vent.", "Start the program."],
                                 reason=OWNER_SAID, today=TODAY)
        self.assertEqual(result["result"]["retracted"], 2)
        self.assertIn('removed "Close the vent."', page.read_text(encoding="utf-8"))

    def test_ordered_list_stays_open_across_an_indented_paragraph(self) -> None:
        page = self.root / SETTINGS
        intro = "The firing limits Juno has set for Kiln Two.\n"
        steps = "10. Start the kiln.\n\n    Check the gauge before continuing.\n20. Check the vent.\n"
        page.write_text(page.read_text(encoding="utf-8").replace(intro, f"{intro}\n{steps}", 1),
                        encoding="utf-8")
        search.build(self.root)
        second = self.line_of(SETTINGS, "20. Check the vent")
        result = retract.execute(self.root, SETTINGS, lines=f"{second}-{second}", expect="Check the vent.",
                                 reason=OWNER_SAID, today=TODAY, dry_run=True)
        self.assertEqual(result["result"]["retracted"], 1)

    def test_a_whole_leaf_may_say_what_it_expects_too(self) -> None:
        before = snapshot(self.root)
        with self.assertRaises(MemoryForestError) as caught:
            retract.execute(self.root, REPAIRS, expect="Kiln Three repairs", reason=OWNER_SAID, today=TODAY)
        self.assertEqual(caught.exception.code, "retract_lines_changed")
        self.assertEqual(caught.exception.details, {"expected": ["Kiln Three repairs"], "path": REPAIRS})
        self.assertEqual(snapshot(self.root), before)
        result = retract.execute(self.root, REPAIRS, expect="Kiln Two repairs", reason=OWNER_SAID, today=TODAY)
        self.assertIs(result["result"]["whole"], True)

    def _indexing_fails_after_the_write(self) -> mock._patch:
        """The index forgets as it does; the indexing that follows the write is refused as a busy file is."""
        real = search._write_held

        def write_held(root, paths, *, forget=frozenset(), **rest):
            if forget:
                return real(root, paths, forget=forget, **rest)
            raise search.index_busy_error("The index file is in use by another program.", path=".forest/index.sqlite")

        return mock.patch.object(search, "_write_held", side_effect=write_held)

    def test_no_search_answers_from_the_page_as_it_stood_before_the_index_takes_it_in(self) -> None:
        bisque = self.line_of(SETTINGS, "- Bisque loads: 1,000 °C")
        with self._indexing_fails_after_the_write():
            lines = retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}", expect=BISQUE, reason=OWNER_SAID,
                                    today=TODAY)
            leaf = retract.execute(self.root, REPAIRS, reason=OWNER_SAID, today=TODAY)
        # A retraction that is written is never told as refused: the answer names what is left to do.
        for result in (lines, leaf):
            self.assertIs(result["written"], True)
            self.assertEqual((result["indexed"], result["reason"], result["next"]),
                             (False, "index_busy", "forest index build"))
        self.assertNotIn("Bisque loads", parse_page((self.root / SETTINGS).read_text(encoding="utf-8")).content_text())

        # Before any build, every door reads the index as the retraction left it: nothing of either page.
        for history in (False, True):
            with self.subTest(include_history=history):
                found = search.query(self.root, "bisque loads unchanged", include_history=history)
                self.assertNotIn("Bisque loads", _texts(found))
                self.assertNotIn(SETTINGS, {path for path, _section in _sections(found)})
                fault = search.query(self.root, "element fault E-1", include_history=history)
                self.assertNotIn(REPAIRS, {path for path, _section in _sections(fault)})
        failed, body = self.tool({"words": "bisque loads unchanged"})
        self.assertEqual((failed, "Bisque loads" in _texts(body)), (False, False))
        failed, body = self.tool({"words": "element fault E-1"})
        self.assertFalse(failed)
        self.assertNotIn(REPAIRS, {path for path, _section in _sections(body)})
        code, out, _err = self.cli("search", "bisque loads unchanged")
        self.assertEqual(code, 0)
        self.assertNotIn("Bisque loads", out)
        code, out, _err = self.cli("search", "element fault E-1", "--json")
        self.assertEqual(code, 0)
        self.assertNotIn(REPAIRS, {path for path, _section in _sections(json.loads(out))})
        self.assertNotIn(SETTINGS, {path for path, _section in _sections(timeline.subject(self.root, "kiln-two"))})
        # The pages the index does not hold are the ones `index status` lists, with the command for them.
        status = search.status(self.root)
        self.assertEqual((status["stale"], status["command"]), ([REPAIRS, SETTINGS], "forest index build"))

        # The build the answer names brings the pages in as they now stand.
        search.build(self.root)
        self.assertEqual(search.status(self.root)["stale"], [])
        self.assertNotIn("Bisque loads", _texts(search.query(self.root, "bisque loads unchanged")))
        self.assertNotIn(REPAIRS, {path for path, _section in _sections(search.query(self.root, "element fault E-1"))})
        history = search.query(self.root, "bisque loads unchanged", include_history=True)
        self.assertIn((SETTINGS, "retracted"), {(path, section["status"]) for path, section in _sections(history)})
        history = search.query(self.root, "element fault E-1", include_history=True)
        self.assertEqual({section["status"] for path, section in _sections(history) if path == REPAIRS}, {"retracted"})

    def test_with_the_index_lock_held_nothing_is_written(self) -> None:
        bisque = self.line_of(SETTINGS, "- Bisque loads: 1,000 °C")
        before = snapshot(self.root)
        with mock.patch.object(retract, "INDEX_WAIT_SECONDS", 0.0), \
                held_in_thread(lambda: hold_lock(self.root, "index", wait_seconds=60, label="test")):
            with self.assertRaises(MemoryForestError) as caught:
                retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}", expect=BISQUE, reason=OWNER_SAID,
                                today=TODAY)
            code, _out, err = self.cli("retract", REPAIRS, "--reason", OWNER_SAID)
        self.assertEqual((caught.exception.code, caught.exception.next_step), ("index_busy", "retry"))
        self.assertIn("Nothing was written.", caught.exception.message)
        self.assertEqual(code, 2)
        self.assertIn("index_busy", err)
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(moves(self.root), [])
        self.assertEqual(archive.listing(self.root, SETTINGS), [])
        self.assertIn("Bisque loads", _texts(search.query(self.root, "bisque loads unchanged")))
        # The same call goes through once the lock is free.
        result = retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}", expect=BISQUE, reason=OWNER_SAID,
                                 today=TODAY)
        self.assertIs(result["indexed"], True)

    def test_when_the_index_cannot_forget_the_page_nothing_is_written(self) -> None:
        bisque = self.line_of(SETTINGS, "- Bisque loads: 1,000 °C")
        before = snapshot(self.root)
        refused = search.index_busy_error("The index file is in use by another program.", path=".forest/index.sqlite")
        with mock.patch.object(search, "_write_held", side_effect=refused):
            with self.assertRaises(MemoryForestError) as caught:
                retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}", expect=BISQUE, reason=OWNER_SAID,
                                today=TODAY)
        self.assertEqual((caught.exception.code, caught.exception.next_step), ("index_busy", "retry"))
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(moves(self.root), [])
        self.assertIn("Bisque loads", _texts(search.query(self.root, "bisque loads unchanged")))

    def test_a_write_that_is_refused_leaves_the_index_holding_the_page(self) -> None:
        bisque = self.line_of(SETTINGS, "- Bisque loads: 1,000 °C")
        before = snapshot(self.root)
        real = retract.run
        calls: list[bool] = []

        def run(root, build, *, dry_run=False, **rest):
            calls.append(dry_run)
            if dry_run:
                return real(root, build, dry_run=True, **rest)
            # The index has forgotten the page by now, and the writer lock is held elsewhere.
            self.assertEqual(search.status(self.root)["stale"], [SETTINGS])
            raise MemoryForestError("lock_busy", "The forest writer lock is held.")

        with mock.patch.object(retract, "run", side_effect=run):
            with self.assertRaises(MemoryForestError) as caught:
                retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}", expect=BISQUE, reason=OWNER_SAID,
                                today=TODAY)
        self.assertEqual(caught.exception.code, "lock_busy")
        self.assertEqual(calls, [True, False])
        self.assertEqual(snapshot(self.root), before)
        self.assertEqual(search.status(self.root)["stale"], [])
        self.assertIn("Bisque loads", _texts(search.query(self.root, "bisque loads unchanged")))

    def test_a_forest_with_no_index_yet_is_retracted_from_and_built(self) -> None:
        self.assertEqual(self.cli("index", "reset")[0], 0)
        self.assertEqual(search.index_state(self.root), "missing")
        bisque = self.line_of(SETTINGS, "- Bisque loads: 1,000 °C")
        result = retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}", expect=BISQUE, reason=OWNER_SAID,
                                 today=TODAY)
        self.assertIs(result["indexed"], True)
        self.assertEqual(search.index_state(self.root), "sound")
        self.assertNotIn("Bisque loads", _texts(search.query(self.root, "bisque loads unchanged")))

    def test_the_command_retracts_and_says_what_it_did(self) -> None:
        bisque = self.line_of(SETTINGS, "- Bisque loads: 1,000 °C")
        code, _out, err = self.cli("retract", SETTINGS, "--lines", f"{bisque}-{bisque}", "--reason", OWNER_SAID)
        self.assertEqual(code, 2)
        self.assertIn("arguments_invalid", err)
        self.assertIn("--expect", err)
        code, out, _err = self.cli("retract", SETTINGS, "--lines", f"{bisque}-{bisque}", "--expect", "Bisque loads: 1,000 °C,",
                                   "--expect", "unchanged.", "--reason", OWNER_SAID, "--dry-run")
        self.assertEqual(code, 0)
        self.assertIs(json.loads(out)["written"], False)
        code, out, _err = self.cli("retract", SETTINGS, "--lines", f"{bisque}-{bisque}", "--expect", BISQUE,
                                   "--reason", OWNER_SAID)
        self.assertEqual(code, 0)
        self.assertIn(f"retracted lines {bisque}-{bisque} of {SETTINGS}", out)
        self.assertIn(f"copy kept: {SETTINGS}", out)
        self.assertIn("index: updated", out)
        code, out, _err = self.cli("retract", REPAIRS, "--reason", OWNER_SAID, "--json")
        self.assertEqual(code, 0)
        body = json.loads(out)
        self.assertEqual((body["ok"], body["indexed"], body["result"]["whole"]), (True, True, True))
        code, _out, err = self.cli("retract", REPAIRS, "--reason", "it was wrong")
        self.assertEqual(code, 2)
        self.assertIn("reason_missing", err)
        self.assertIn(f"{SETTINGS}#update-record", self.cli("search", "bisque loads unchanged", "--include-history")[1])
        self.assertIn("[retracted]", self.cli("search", "bisque loads unchanged", "--include-history")[1])
        self.assertNotIn("[retracted]", self.cli("search", "bisque loads unchanged")[1])


class _Limits:
    """A deterministic provider: one axis for the old limit, one for the current one, one for the fault."""

    name = "openai-compatible"
    # Words no page of the forest holds, so only a vector can find anything.
    OLD = "antecedent maximum"
    NOW = "prevailing maximum"

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._one(text) for text in texts]

    def _one(self, text: str) -> list[float]:
        old = 1.0 if "1,222" in text or text == self.OLD else 0.0
        now = 1.0 if "1,196" in text or text == self.NOW else 0.0
        if "E-1" in text:
            return [1.0, 0.0, 2.0]
        return [old, now, 0.0 if old or now else 1.0]


class VectorHistoryTests(HistoryTestCase):
    """A vector ranks a statement by what it says now; what a page used to say ranks only its history."""

    def setUp(self) -> None:
        super().setUp()
        settings = self.root / "forest.toml"
        settings.write_text(settings.read_text(encoding="utf-8").replace(
            'provider = "none"', 'provider = "openai-compatible"'), encoding="utf-8")
        embeddings.register(_Limits())
        self.addCleanup(lambda: embeddings.unregister(_Limits.name))
        search.build(self.root)

    def _ranked(self, question: str, **kwargs: bool) -> list[tuple[str, list[str]]]:
        found = search.query(self.root, question, **kwargs)
        self.assertEqual(found["vectors"], "used")
        return [(page["path"], page["why"]) for page in found["results"]]

    def test_history_does_not_rank_a_current_statement(self) -> None:
        # The old limit stands in a superseded Timeline line and in a record's `was "…"`, both in units
        # whose current text says only the new limit. Nothing current is about the old limit but, a
        # little, the repairs page: it alone is found, and the page that holds the history is not.
        self.assertEqual(self._ranked(_Limits.OLD), [(REPAIRS, ["vector: 0.45"])])

    def test_history_does_not_water_down_a_current_statement(self) -> None:
        found = search.query(self.root, _Limits.NOW)
        self.assertEqual(found["results"][0]["path"], SETTINGS)
        current = {section["address"]: section for section in _current(found)[0]["sections"]}
        # The Timeline section's current line is scored alone: with its superseded line it scored 0.71.
        self.assertEqual(current[f"{SETTINGS}#timeline"]["why"], ["vector: 1.00"])
        self.assertNotIn(f"{SETTINGS}#update-record", current)
        self.assertNotIn("1,222", _texts({"results": _current(found)}))
        # The superseded line of the section the vector found comes with it, after what is current.
        line = self.line_of(SETTINGS, "- [superseded 2042-05-14]")
        self.assertEqual(_marks(found), [(SETTINGS, line, f"{SETTINGS}#update-record")])

    def test_history_is_ranked_by_its_own_text_when_it_is_asked_for(self) -> None:
        ranked = self._ranked(_Limits.OLD, include_history=True)
        self.assertEqual([path for path, _why in ranked], [SETTINGS, REPAIRS])
        self.assertEqual(ranked[0][1], ["vector: 0.71"])
        found = search.query(self.root, _Limits.OLD, include_history=True)
        marked = {(section["address"], section["status"]) for path, section in _sections(found) if path == SETTINGS}
        self.assertEqual(marked, {(f"{SETTINGS}#timeline", "superseded"), (f"{SETTINGS}#update-record", "superseded")})
        self.assertTrue(all("1,222" in section["text"] for path, section in _sections(found) if path == SETTINGS))

    def test_a_retracted_line_stops_ranking_its_page(self) -> None:
        for opening, count in (("- 2042-05-14 09:15 America/Halifax", 1), ("- Glaze loads: cone 5", 2)):
            line = self.line_of(SETTINGS, opening)
            retract.execute(self.root, SETTINGS, lines=f"{line}-{line}",
                            expect=self.exact_lines(SETTINGS, *range(line, line + count)),
                            reason=OWNER_SAID, today=TODAY)
        # Nothing the page says now is about the limit; its record still tells what it used to say.
        self.assertNotIn(SETTINGS, [path for path, _why in self._ranked(_Limits.NOW)])
        self.assertIn(SETTINGS, [path for path, _why in self._ranked(_Limits.NOW, include_history=True)])
