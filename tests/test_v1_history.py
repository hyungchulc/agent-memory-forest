"""What a search leaves out unless history is asked for, and retraction at the owner's word.

The pottery studio, Juno, Kiln Two and the bots are invented (the synthetic forest of ``examples/``).
Nothing here is a real person, studio or transcript.
"""

from __future__ import annotations

import bounds  # every invocation has a deadline

import json
import sys
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_v1_move import moves, snapshot  # noqa: E402
from v1_support import ForestTestCase  # noqa: E402

from memory_forest import (  # noqa: E402
    archive, levels, lint, maps, mcp, movelog, record, registry, retract, search, timeline, validate,
)
from memory_forest.cli import forest_main  # noqa: E402
from memory_forest.config import load_config  # noqa: E402
from memory_forest.errors import MemoryForestError  # noqa: E402
from memory_forest.model import parse_page  # noqa: E402

TODAY = "2042-06-01"
SETTINGS = "04 stm/studio/kiln-two/settings.md"
REPAIRS = "04 stm/studio/kiln-two/repairs.md"
OLD = "04 stm/studio/kiln-two/first-limits.md"
STUDIO_LTM = "02 ltm/studio_LTM.md"
BOARD = "03 mtm/studio/kiln-two.md"
OWNER_SAID = 'Juno said "that was never the limit"'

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


def _sections(payload: dict) -> list[tuple[str, dict]]:
    return [(page["path"], section) for page in payload["results"] for section in page["sections"]]


def _texts(payload: dict) -> str:
    return "\n".join(section["text"] for _path, section in _sections(payload))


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

    def assert_forest_sound(self) -> None:
        self.assertEqual(registry.check(self.root), [])
        self.assertEqual(maps.check(self.root), [])
        self.assertEqual(levels.check(self.root), [])
        report = lint.lint(self.root)
        self.assertEqual([(hit.code, hit.path, hit.line) for hit in report.hits], [])
        self.assertEqual(self.cli("check")[0], 0)
        self.assertEqual(self.cli("archive", "check")[0], 0)


class SearchHistoryTests(HistoryTestCase):
    """Negative recall: what the forest no longer says does not answer a search that did not ask for it."""

    def setUp(self) -> None:
        super().setUp()
        (self.root / OLD).write_text(OLD_LEAF, encoding="utf-8")
        search.build(self.root)

    def test_a_default_search_never_returns_a_superseded_line_or_a_records_old_value(self) -> None:
        # Cone 6 (1,222 °C) stands only in a `[superseded …]` Timeline line and in a record's `was "…"`.
        found = search.query(self.root, "1,222")
        self.assertEqual(found["results"], [])
        self.assertNotIn("include_history", found)
        code, out, _err = self.cli("search", "1,222", "--json")
        self.assertEqual((code, json.loads(out)["results"]), (0, []))
        failed, body = self.tool({"words": "1,222"})
        self.assertFalse(failed)
        self.assertEqual(body["results"], [])

    def test_a_default_search_never_returns_a_superseded_leaf(self) -> None:
        self.assertEqual(search.query(self.root, "quillmark")["results"], [])
        failed, body = self.tool({"words": "quillmark"})
        self.assertEqual((failed, body["results"]), (False, []))
        code, out, _err = self.cli("search", "quillmark")
        self.assertEqual(code, 0)
        self.assertNotIn("quillmark", out)
        self.assertNotIn(OLD, out)

    def test_the_current_statement_is_returned_without_the_history_beside_it(self) -> None:
        found = search.query(self.root, "glaze loads cone 5")
        by_address = {section["address"]: section for _path, section in _sections(found)}
        current = by_address[f"{SETTINGS}#timeline"]
        self.assertIn("cone 5 (1,196 °C)", current["text"])
        self.assertNotIn("1,222", _texts(found))
        self.assertNotIn("superseded", _texts(found))
        # What was left out is counted, so the caller knows there is history to ask for.
        self.assertEqual(current["history"], {"superseded": 1})
        self.assertNotIn("status", current)
        self.assertNotIn(f"{SETTINGS}#update-record", by_address)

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

    def test_the_cli_says_what_a_default_search_left_out(self) -> None:
        code, out, _err = self.cli("search", "glaze loads cone 5")
        self.assertEqual(code, 0)
        self.assertIn("(history left out: 1 superseded; --include-history shows it)", out)
        self.assertNotIn("1,222", out)


class RetractTests(HistoryTestCase):
    def setUp(self) -> None:
        super().setUp()
        search.build(self.root)

    def test_retracted_lines_leave_the_page_and_every_default_search(self) -> None:
        bisque = self.line_of(SETTINGS, "- Bisque loads: 1,000 °C")
        self.assertIn("Bisque loads", _texts(search.query(self.root, "bisque loads unchanged")))
        before = (self.root / SETTINGS).read_bytes()
        result = retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}", reason=OWNER_SAID, today=TODAY)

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

    def test_a_new_index_does_not_bring_back_what_was_retracted(self) -> None:
        bisque = self.line_of(SETTINGS, "- Bisque loads: 1,000 °C")
        retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}", reason=OWNER_SAID, today=TODAY)
        retract.execute(self.root, REPAIRS, reason=OWNER_SAID, today=TODAY)
        self.assertEqual(self.cli("index", "reset")[0], 0)
        search.build(self.root)
        self.assertNotIn("Bisque loads", _texts(search.query(self.root, "bisque loads unchanged")))
        self.assertNotIn(REPAIRS, {path for path, _section in _sections(search.query(self.root, "element fault E-1"))})

    def test_the_lines_under_a_statement_go_with_it_as_one_record_line(self) -> None:
        glaze = self.line_of(SETTINGS, "- Glaze loads: cone 5")
        result = retract.execute(self.root, SETTINGS, lines=f"{glaze}-{glaze}", reason=OWNER_SAID, today=TODAY)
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
        retract.execute(self.root, SETTINGS, lines=f"{paragraph}-{paragraph}", reason=OWNER_SAID, today=TODAY)
        first = self.line_of(SETTINGS, "- [superseded 2042-05-14]")
        result = retract.execute(self.root, SETTINGS, lines=f"{first}-{first + 1}", reason=OWNER_SAID, today=TODAY)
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
        retract.execute(self.root, STUDIO_LTM, lines=f"{line}-{line}", reason=OWNER_SAID, today=TODAY)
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
        retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}", reason=OWNER_SAID, today=TODAY)
        shown = _texts(timeline.subject(self.root, "kiln-two"))
        self.assertNotIn("Bisque loads", shown)
        # A superseded line is part of the course of things and stays, with its mark.
        self.assertIn("[superseded 2042-05-14]", shown)

    def test_a_dry_run_writes_nothing(self) -> None:
        before = snapshot(self.root)
        bisque = self.line_of(SETTINGS, "- Bisque loads: 1,000 °C")
        result = retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}", reason=OWNER_SAID, today=TODAY,
                                 dry_run=True)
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
                retract.execute(self.root, SETTINGS, lines=lines, reason=OWNER_SAID, today=TODAY)
            self.assertEqual(caught.exception.code, "arguments_invalid", what)
        leaves = self.line_of(BOARD, "- `settings.md`")
        with self.assertRaises(MemoryForestError) as caught:
            retract.execute(self.root, BOARD, lines=f"{leaves}-{leaves}", reason=OWNER_SAID, today=TODAY)
        self.assertEqual(caught.exception.code, "arguments_invalid")
        refused = {
            "read_lines": dict(path=SETTINGS, lines="3"),
            "read_lines_empty": dict(path=SETTINGS, lines=f"{len(text) + 5}-{len(text) + 9}"),
            "page_missing": dict(path="04 stm/studio/kiln-two/no-such-leaf.md"),
            "path_not_in_forest": dict(path="05 daily/2042-05-14.md", lines="3-3"),
            "not_a_leaf": dict(path=BOARD),
        }
        for code, arguments in refused.items():
            with self.subTest(code=code), self.assertRaises(MemoryForestError) as caught:
                retract.execute(self.root, reason=OWNER_SAID, today=TODAY, **arguments)
            self.assertEqual((caught.exception.code, caught.exception.next_step), (code, "fix"))
        blank = text.index("## Timeline")  # the empty line above the heading
        with self.assertRaises(MemoryForestError) as caught:
            retract.execute(self.root, SETTINGS, lines=f"{blank}-{blank}", reason=OWNER_SAID, today=TODAY)
        self.assertEqual(caught.exception.code, "read_lines_empty")
        self.assertEqual(snapshot(self.root), before)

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

    def test_a_written_retraction_is_never_told_as_refused_when_the_index_is_busy(self) -> None:
        bisque = self.line_of(SETTINGS, "- Bisque loads: 1,000 °C")
        with mock.patch.object(search, "update_files", return_value={"busy": True, "reason": "index_busy"}):
            result = retract.execute(self.root, SETTINGS, lines=f"{bisque}-{bisque}", reason=OWNER_SAID, today=TODAY)
        self.assertEqual((result["indexed"], result["reason"], result["next"]),
                         (False, "index_busy", "forest index build"))
        self.assertNotIn("Bisque loads", parse_page((self.root / SETTINGS).read_text(encoding="utf-8")).content_text())
        with mock.patch.object(search, "update_files", side_effect=MemoryForestError("index_busy", "held")):
            result = retract.execute(self.root, REPAIRS, reason=OWNER_SAID, today=TODAY)
        self.assertEqual((result["indexed"], result["reason"]), (False, "index_busy"))
        # The build the answer names brings the index up to the pages.
        search.build(self.root)
        self.assertNotIn("Bisque loads", _texts(search.query(self.root, "bisque loads unchanged")))
        self.assertNotIn(REPAIRS, {path for path, _section in _sections(search.query(self.root, "element fault E-1"))})

    def test_the_command_retracts_and_says_what_it_did(self) -> None:
        bisque = self.line_of(SETTINGS, "- Bisque loads: 1,000 °C")
        code, out, _err = self.cli("retract", SETTINGS, "--lines", f"{bisque}-{bisque}", "--reason", OWNER_SAID,
                                   "--dry-run")
        self.assertEqual(code, 0)
        self.assertIs(json.loads(out)["written"], False)
        code, out, _err = self.cli("retract", SETTINGS, "--lines", f"{bisque}-{bisque}", "--reason", OWNER_SAID)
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
