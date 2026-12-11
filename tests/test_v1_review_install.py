"""An install after the 1.0.0b2 review: one whose files are symbolic links (``uv pip install
--link-mode=symlink``, setuptools' strict editable mode) behaves as an ordinary install does.

The layout is made here from the package the test imports: a folder ``memory_forest`` whose folders are real
and whose every file is a symbolic link to the package's file, which is what uv's symlink link mode leaves in
site-packages. Each test runs one documented command through ``python -m memory_forest.forest`` twice:
against the package as it stands (the control, class ``OrdinaryInstall``) and against the linked layout
(class ``LinkedInstall``). The documented behaviour is the same in both.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bounds  # noqa: E402,F401  every invocation has a deadline

import memory_forest  # noqa: E402

PACKAGE = Path(memory_forest.__file__).resolve().parent


def linked_copy(target: Path) -> Path:
    """``target/memory_forest``: real folders, every file a symbolic link to the package's own file."""
    for folder, folders, files in os.walk(PACKAGE):
        folders[:] = [name for name in folders if name != "__pycache__"]
        there = target / "memory_forest" / Path(folder).relative_to(PACKAGE)
        there.mkdir(parents=True, exist_ok=True)
        for name in files:
            os.symlink(Path(folder) / name, there / name)
    return target


class Commands:
    site: Path
    work: Path

    def forest(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        environment = {**os.environ, "PYTHONPATH": str(self.site), "PYTHONDONTWRITEBYTECODE": "1"}
        return subprocess.run([sys.executable, "-m", "memory_forest.forest", *arguments], cwd=self.work,
                              env=environment, capture_output=True, text=True, timeout=60)

    def agent_id(self, name: str) -> str:
        done = self.forest("setup", "--root", "new-forest", "--as", name, "--main", "no", "--conversations",
                           "none", "--keeper", "nobody", "--dry-run", "--json")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return json.loads(done.stdout)["agent"]["id"]

    def test_forest_guide_prints_the_guide(self) -> None:
        # README.md:48 "Run `forest guide` and follow it."; docs/tools.md:978 "prints a guide an agent follows".
        for part in ("setup", "routine", "use", "contract"):
            with self.subTest(part=part):
                done = self.forest("guide", part)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertTrue(done.stdout.startswith("# "), done.stdout[:200])

    def test_an_agents_id_is_made_by_the_letter_tables(self) -> None:
        # docs/contract.md:182-189, the contract's own examples, and "a Latin letter with an accent becomes
        # its base letter".
        for name, expected in (("스카우트", "seukauteu"), ("スカウト", "sukauto"), ("Разведчик", "razvedchik"),
                               ("Θάλεια", "thaleia"), ("Café Zoë", "cafe-zoe"), ("Kiln Bot", "kiln-bot")):
            with self.subTest(name=name):
                self.assertEqual(self.agent_id(name), expected)

    def test_a_time_phrase_is_answered(self) -> None:
        # README.md:358 `forest timeline query "yesterday evening" --as kiln-bot`.
        made = self.forest("init", "forest-for-time")
        self.assertEqual(made.returncode, 0, made.stdout + made.stderr)
        for phrase in ("yesterday evening", "어제"):
            with self.subTest(phrase=phrase):
                done = self.forest("timeline", "query", phrase, "--root", "forest-for-time", "--json")
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertTrue(json.loads(done.stdout)["ok"])


class OrdinaryInstall(Commands, unittest.TestCase):
    """The control: the package as it stands, its files regular files."""

    def setUp(self) -> None:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.work = Path(holder.name)
        self.site = PACKAGE.parent


class LinkedInstall(Commands, unittest.TestCase):
    """The same package with every file a symbolic link, as a symlink-mode installer leaves it."""

    def setUp(self) -> None:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.work = Path(holder.name) / "work"
        self.work.mkdir()
        self.site = linked_copy(Path(holder.name) / "site")
        self.assertTrue((self.site / "memory_forest" / "guide" / "setup.md").is_symlink())


class LinkedFolders(Commands, unittest.TestCase):
    """The package's files are real, and its three data folders are links to folders kept elsewhere."""

    def setUp(self) -> None:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.work = Path(holder.name) / "work"
        self.work.mkdir()
        self.site = Path(holder.name) / "site"
        shutil.copytree(PACKAGE, self.site / "memory_forest", ignore=shutil.ignore_patterns("__pycache__"))
        store = Path(holder.name) / "store"
        store.mkdir()
        for name in ("guide", "letters", "phrases"):
            shutil.move(self.site / "memory_forest" / name, store / name)
            os.symlink(store / name, self.site / "memory_forest" / name)


if __name__ == "__main__":
    unittest.main()
