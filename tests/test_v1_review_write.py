"""The write path after the 1.0.0b2 review: each test states documented behaviour the release broke.

An owner's removal line whose quoted statement says ``Why:`` or ``Source:`` itself is still the owner's
line (contract, section 4, Record trim and Retraction). A 0.3 writer killed while it rebuilds the index is
recovered by the next write. A torn last line in the archive manifest or the move log (what a crash
inside an append leaves) does not swallow the next row, and a commit that is rolled back leaves no row
of its own. The workshop, Tobin, the studio and Juno are invented.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bounds  # noqa: E402,F401  every invocation has a deadline

from test_v1_history import OWNER_SAID, SETTINGS, TODAY, HistoryTestCase  # noqa: E402
from v1_checks_support import OWNER_LEAF, STAND, CheckForestTestCase, leaf  # noqa: E402

from memory_forest import audit_forest, initialize_forest, load_forest_identity, validate_forest  # noqa: E402
from memory_forest import archive, locking, movelog, record, retract, search  # noqa: E402
from memory_forest.config import parse_config  # noqa: E402
from memory_forest.errors import MemoryForestError  # noqa: E402
from memory_forest.model import RecordLine, parse_page  # noqa: E402
from memory_forest.record import Kind, classify  # noqa: E402
from memory_forest.writer import DAILY_PLAN_SCHEMA, apply_daily  # noqa: E402

STAND_UP = "03 mtm/workshop/truing-stand"
CONFIG = parse_config('[owner]\nid = "tobin-reel"\nname = "Tobin"\naliases = ["Tobin Reel"]\n')
OWNER = 'Tobin said "that was never a rule of mine"'
# The tool's own renderer writes these lines (retract.py builds its line with RecordLine.make).
WITH_WHY = RecordLine.make("2051-01-01", "the lending rule", removed="Never lend the stand. Why: it came back bent.",
                           why=OWNER).render()
WITH_SOURCE = RecordLine.make("2051-01-01", "the clamp", removed="The clamp holds 12 Nm. Source: the maker's sheet.",
                              why=OWNER).render()
PLAIN = RecordLine.make("2051-01-01", "the old rim", removed="A spare 26-inch rim.", why=OWNER).render()


def change(day: str, width: int = 60) -> str:
    return f'- {day} — clamp torque: was "{"a" * width}", now "b".'


class ClassifyTests(CheckForestTestCase):
    def test_control_a_plain_removal_is_the_owner_s(self) -> None:
        self.assertIs(classify(PLAIN, config=CONFIG), Kind.OWNER_WORDS)

    def test_a_removed_statement_that_holds_why_is_the_owner_s(self) -> None:
        self.assertIs(classify(WITH_WHY, config=CONFIG), Kind.OWNER_WORDS, WITH_WHY)

    def test_a_removed_statement_that_holds_source_is_the_owner_s(self) -> None:
        self.assertIs(classify(WITH_SOURCE, config=CONFIG), Kind.OWNER_WORDS, WITH_SOURCE)


class TrimTests(CheckForestTestCase):
    def record_of(self, root) -> list[str]:
        return record.record_lines(parse_page((root / STAND).read_text(encoding="utf-8")))

    def test_a_small_record_keeps_the_owner_s_removal(self) -> None:
        """Under the budget nothing but a run's note moves; the owner's removal is no run's note."""
        root = self.workshop({STAND: leaf("truing-stand", STAND_UP, record="\n".join([WITH_WHY, change("2051-01-02", 10)]))})
        result = record.trim_page(root, STAND)
        self.assertEqual(result.plan.moved, (), "the owner's removal line was moved out of the page")
        self.assertIn(WITH_WHY, self.record_of(root))

    def test_a_record_over_the_budget_keeps_the_owner_s_removal_whatever_its_age(self) -> None:
        lines = [WITH_WHY, WITH_SOURCE, PLAIN, *(change(f"2051-02-{day:02d}") for day in range(1, 29))]
        root = self.workshop({STAND: leaf("truing-stand", STAND_UP, record="\n".join(lines))})
        self.assertTrue(record.trim_page(root, STAND).written)
        kept = self.record_of(root)
        self.assertIn(PLAIN, kept)  # the control: this one stays on the released code
        self.assertIn(WITH_WHY, kept)
        self.assertIn(WITH_SOURCE, kept)


class RetractDoorTests(HistoryTestCase):
    INTRO = "The firing limits Juno has set for Kiln Two.\n"

    def put(self, block: str) -> None:
        page = self.root / SETTINGS
        page.write_text(page.read_text(encoding="utf-8").replace(self.INTRO, self.INTRO + "\n" + block, 1),
                        encoding="utf-8")
        search.build(self.root)

    def retract_line(self, statement: str) -> str:
        self.put(statement + "\n")
        number = self.line_of(SETTINGS, statement[:14])
        try:
            retract.execute(self.root, SETTINGS, lines=f"{number}-{number}", expect=statement, reason=OWNER_SAID,
                            today=TODAY)
        except MemoryForestError as refused:
            return f"refused: {refused.code}"
        return "retracted"

    def test_control_a_plain_statement_is_retracted(self) -> None:
        self.assertEqual(self.retract_line("Glaze loads may run overnight."), "retracted")

    def test_a_statement_with_its_why_is_retracted_at_the_owner_s_word(self) -> None:
        self.assertEqual(self.retract_line("Never fire above cone 6. Why: the shelves warp."), "retracted")

    def test_a_statement_with_its_source_is_retracted_at_the_owner_s_word(self) -> None:
        self.assertEqual(self.retract_line("Glaze loads stop at 1,222 °C. Source: the kiln manual."), "retracted")


# The child applies the plan and is killed (SIGKILL, as a power cut or an OOM kill would) in the middle of the
# index transaction: after the first document's rows were inserted, before the commit.
CHILD = r"""
import json, os, signal, sys
import memory_forest.index as index
from memory_forest.writer import apply_daily

real = index.immediate_parent_path
calls = 0

def killed_on_the_second_document(route):
    global calls
    calls += 1
    if calls == 2:
        os.kill(os.getpid(), signal.SIGKILL)
    return real(route)

index.immediate_parent_path = killed_on_the_second_document
apply_daily(sys.argv[1], json.loads(open(sys.argv[2], encoding="utf-8").read()))
"""


class KilledIndexTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.parent = Path(self.temporary.name).resolve()
        self.root = self.parent / "forest"
        initialize_forest(self.root)
        self.plan = {
            "schema_version": DAILY_PLAN_SCHEMA,
            "forest_id": load_forest_identity(self.root),
            "transaction_id": "a" * 64,
            "date": "2042-04-13",
            "entries": [{"entry_id": "entry-1", "source_record_ids": ["record-1"],
                         "summary": "A wholly fictional source summary."}],
            "provenance": {"packet_sha256": "b" * 64, "result_sha256": "c" * 64, "batch_id": "a" * 64},
        }
        self.journal = Path(str(self.root) + ".write-journal")
        self.lock = Path(str(self.root) + ".maintenance.lock")

    def kill_a_writer_inside_its_index_transaction(self) -> list[str]:
        plan_file = self.parent / "plan.json"
        plan_file.write_text(json.dumps(self.plan), encoding="utf-8")
        done = subprocess.run([sys.executable, "-c", CHILD, str(self.root), str(plan_file)], capture_output=True,
                              check=False)
        self.assertEqual(done.returncode, -signal.SIGKILL, done.stderr.decode()[-400:])
        left = sorted(entry.name for entry in os.scandir(self.journal))
        # What the kill left: the lock (documented: cleared by hand once it is verified stale) and the journal.
        self.assertTrue(self.lock.is_dir())
        self.lock.rmdir()
        return left

    def test_the_setup_is_a_kill_inside_the_index_transaction(self) -> None:
        left = self.kill_a_writer_inside_its_index_transaction()
        self.assertIn("manifest.json", left)
        self.assertTrue(any(name.startswith("index-") and name.endswith(".tmp-journal") for name in left), left)

    def test_the_next_write_recovers_and_applies_the_plan(self) -> None:
        left = self.kill_a_writer_inside_its_index_transaction()
        try:
            result = apply_daily(self.root, self.plan)
        except MemoryForestError as refused:
            self.fail(f"the next write is refused with {refused.code} ({refused.message}); the journal held {left}")
        self.assertTrue(result["ok"])
        self.assertFalse(result["already_applied"])
        self.assertFalse(self.journal.exists())
        self.assertTrue(validate_forest(self.root)["ok"])
        self.assertTrue(audit_forest(self.root)["ok"])

    def test_a_second_try_is_not_stuck_either(self) -> None:
        self.kill_a_writer_inside_its_index_transaction()
        codes = []
        for _ in range(2):
            try:
                apply_daily(self.root, self.plan)
                codes.append("ok")
            except MemoryForestError as refused:
                codes.append(refused.code)
        self.assertEqual(codes[0], "ok", codes)


TORN = b'{"archive_file": "2051-03-02/04 stm/workshop/truing-stand/rep'  # an append cut inside its line


class TornManifestTests(CheckForestTestCase):
    def test_control_without_a_torn_tail_the_archived_page_is_listed(self) -> None:
        root = self.workshop()
        archive.put(root, STAND, reason="kept before a rewrite", keep=True)
        archive.put(root, OWNER_LEAF, reason="the page was folded into another")
        self.assertFalse((root / OWNER_LEAF).exists())
        self.assertIsNotNone(archive.latest(root, OWNER_LEAF))

    def test_a_page_archived_after_a_torn_append_is_still_in_the_archive(self) -> None:
        root = self.workshop()
        archive.put(root, STAND, reason="kept before a rewrite", keep=True)
        manifest = root / ".forest/archive/manifest.jsonl"
        with open(manifest, "ab") as handle:
            handle.write(TORN)
        text = (root / OWNER_LEAF).read_bytes()
        entry = archive.put(root, OWNER_LEAF, reason="the page was folded into another")
        self.assertFalse((root / OWNER_LEAF).exists())  # the tool removed the page: its copy is all that is left
        self.assertTrue((root / ".forest/archive" / entry.archive_file).is_file())
        listed = [item.path for item in archive.entries(root)]
        self.assertIn(OWNER_LEAF, listed, "the manifest row of the removed page cannot be read")
        try:
            shown = archive.show(root, OWNER_LEAF)
        except MemoryForestError as refused:
            self.fail(f"`forest archive show` answers {refused.code} for a page the archive holds")
        self.assertEqual(shown, text)

    def test_a_move_logged_after_a_torn_append_is_still_resolved(self) -> None:
        root = self.workshop()
        movelog.append(root, [movelog.record("move", "04 stm/workshop/old/a.md", "04 stm/workshop/old/b.md")])
        with open(root / ".forest/moves.jsonl", "ab") as handle:
            handle.write(b'{"from": "04 stm/workshop/old/x.md", "oper')
        movelog.append(root, [movelog.record("move", "04 stm/workshop/people/tobin.md", OWNER_LEAF)])
        self.assertEqual([item.to_path for item in movelog.read(root)], ["04 stm/workshop/old/b.md", OWNER_LEAF])
        self.assertEqual(movelog.resolve(root, "04 stm/workshop/people/tobin.md").path, OWNER_LEAF)


class WholeLinesSizeTests(CheckForestTestCase):
    """What a rolled-back commit cuts an append-only file back to: its whole lines, so that the row the
    commit appended after a torn tail goes with the tail."""

    def test_an_absent_or_empty_file_has_no_lines(self) -> None:
        root = self.workshop()
        self.assertEqual(locking.whole_lines_size(root / ".forest/moves.jsonl"), 0)
        (root / ".forest").mkdir(exist_ok=True)
        (root / ".forest/moves.jsonl").write_bytes(b"")
        self.assertEqual(locking.whole_lines_size(root / ".forest/moves.jsonl"), 0)

    def test_a_torn_last_line_is_not_counted(self) -> None:
        root = self.workshop()
        movelog.append(root, [movelog.record("move", "04 stm/workshop/old/a.md", "04 stm/workshop/old/b.md")])
        log = root / ".forest/moves.jsonl"
        whole = log.stat().st_size
        self.assertEqual(locking.whole_lines_size(log), whole)
        with open(log, "ab") as handle:
            handle.write(b'{"from": "04 stm/workshop/old/x.md", "oper')
        self.assertEqual(locking.whole_lines_size(log), whole)
        movelog.append(root, [movelog.record("move", "04 stm/workshop/people/tobin.md", OWNER_LEAF)])
        # The torn tail is gone and the new row stands whole after the first.
        self.assertEqual(log.read_bytes().count(b"\n"), 2)
        self.assertEqual(locking.whole_lines_size(log), log.stat().st_size)


if __name__ == "__main__":
    unittest.main()
