"""A subject has one rule list, and a read of any of its leaves shows that list whole (contract, section 5)."""

from __future__ import annotations

import io
import json
import shutil
import sys
from contextlib import redirect_stdout
from pathlib import Path

import bounds  # installs a deadline for every unittest invocation

sys.path.insert(0, str(Path(__file__).resolve().parent))

from v1_support import ForestTestCase  # noqa: E402

from memory_forest import cli, lint, mcp, move, movelog, retract, search  # noqa: E402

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

    def test_promoted_subject_rules_reach_cli_and_mcp(self) -> None:
        board = self.root / KILN
        settings = "04 stm/studio/kiln-two/settings.md"
        old = board.read_text(encoding="utf-8")
        new = old.replace("ten firings", "twelve firings").replace(
            "## Rules\n\n", f"## Rules\n\n- Ventilate before every firing (as of 2042-05-14; source `{settings}`)\n")
        board.write_text(new, encoding="utf-8")

        def check(path: str, home: str) -> None:
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(cli.forest_main(["read", path, "--root", str(self.root),
                                                 "--as", "studio-hub", "--lines", "1-2", "--json"]), 0)
            response = mcp._call(self.root, "studio-hub",
                                 {"name": "memory_read", "arguments": {"path": path, "lines": "1-2"}}, "stdio")
            self.assertFalse(response["isError"], response)
            for payload in (json.loads(out.getvalue()), json.loads(response["content"][0]["text"])):
                results = payload["results"]
                self.assertEqual(results[0]["path"], path)
                self.assertEqual([page["path"] for page in results[1:]], [home])
                rules = " ".join(item["text"] for item in results[1]["sections"])
                self.assertIn("twelve firings", rules)
                self.assertIn("Ventilate before every firing", rules)
                self.assertNotIn("ten firings", rules)

        check(REPAIRS, KILN)
        move.execute(self.root, "promote", subject="kiln-two", today="2042-05-15")
        check(movelog.resolve(self.root, REPAIRS).path, "02 ltm/kiln-two_LTM.md")
        # The rule leaf is cited on the promoted tree, so the new upkeep check stays quiet.
        self.assertFalse(lint.rule_not_listed(lint.ForestView.open(self.root)))
        tree = self.root / "02 ltm/kiln-two_LTM.md"
        tree.write_text(tree.read_text(encoding="utf-8").replace(
            "04 stm/kiln-two/settings/settings.md", "04 stm/kiln-two/repairs/repairs.md"), encoding="utf-8")
        self.assertIn("04 stm/kiln-two/settings/settings.md",
                      [hit.path for hit in lint.rule_not_listed(lint.ForestView.open(self.root))])

    def test_single_leaf_rules_survive_narrowed_reads_and_branch_promotion(self) -> None:
        path = "04 stm/people/acquaintances/odile-brask.md"
        leaf = self.root / path
        rule = "Split the stall fee evenly."
        leaf.write_text(leaf.read_text(encoding="utf-8").replace(
            "## Daily totals", f"## Rules\n\n- {rule} Juno's rule (as of 2042-05-14; source `{path}#rules`)\n"
            "  Split all shared service charges too.\n\n- Keep receipts.\n  Save a copy of each receipt.\n\n## Daily totals"),
            encoding="utf-8")
        for spec, opts in ((path, {}), (path + "#shared-stall", {}), (path, {"lines": (1, 2)})):
            payload = search.read(self.root, spec, reader="studio-hub", **opts)
            self.assertEqual(payload["results"][0]["path"], path)
            joined = "\n".join(s["text"] for p in payload["results"] for s in p["sections"])
            self.assertEqual(joined.count(rule), 1)
        move.execute(self.root, "promote", subject="odile-brask", today="2042-05-15")
        resolved = movelog.resolve(self.root, path).path
        result = self.rules(resolved, "studio-hub", lines=(1, 2))
        self.assertIn(rule, result["03 mtm/people/odile-brask.md"][0][1])
        self.assertTrue(result["03 mtm/people/odile-brask.md"][0][1].startswith("## Rules\n\n-"))
        self.assertIn(resolved + "#rules", result["03 mtm/people/odile-brask.md"][0][1])
        self.assertIn("  Split all shared service charges too.\n\n- Keep receipts.\n  Save a copy of each receipt.",
                      result["03 mtm/people/odile-brask.md"][0][1])

    def test_history_is_not_carried_as_current_rules(self) -> None:
        path = "04 stm/people/acquaintances/odile-brask.md"
        rule = "Split the stall fee evenly."
        for status in ("retracted", "superseded"):
            with self.subTest(status=status):
                root = self.root.parent / status
                shutil.copytree(self.root, root)
                leaf = root / path
                leaf.write_text(leaf.read_text(encoding="utf-8").replace(
                    "## Daily totals", f"## Rules\n\n- {rule} (as of 2042-05-14; source `05 daily/2042-05-14.md`)\n\n## Daily totals"),
                    encoding="utf-8")
                if status == "retracted":
                    retract.execute(root, path, reason='Juno: "forget what I said about Odile"', today="2042-05-15")
                else:
                    replacement = "04 stm/people/acquaintances/odile-brask-market.md"
                    (root / replacement).write_text((self.root / path).read_text(encoding="utf-8").replace(
                        "subtopic: profile", "subtopic: market"), encoding="utf-8")
                    leaf.write_text(leaf.read_text(encoding="utf-8").replace(
                        "kind: conversation", f"kind: conversation\nstatus: superseded\nsuperseded_by: {replacement}"),
                        encoding="utf-8")
                payload = search.read(root, path, reader="studio-hub", lines=(1, 2))
                self.assertFalse(any("rules" in s["why"] for p in payload["results"] for s in p["sections"]))
                move.execute(root, "promote", subject="odile-brask", today="2042-05-15")
                board = root / "03 mtm/people/odile-brask.md"
                self.assertNotIn(rule, board.read_text(encoding="utf-8"))
                resolved = movelog.resolve(root, path).path
                self.assertIn(rule, (root / resolved).read_text(encoding="utf-8"))
                self.assertFalse(any("rules" in p["why"] for p in
                                     search.read(root, resolved, reader="studio-hub", lines=(1, 2))["results"]))
                if status == "superseded":
                    active = movelog.resolve(root, replacement).path
                    self.assertFalse(any("rules" in p["why"] for p in
                                         search.read(root, active, reader="studio-hub", lines=(1, 2))["results"]))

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
