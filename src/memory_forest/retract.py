"""``forest retract``: take back what a page says, at the owner's word (contract, section 4).

A retraction is a soft delete. Nothing leaves the forest's history, and nothing of what was taken back
answers a search that does not ask for history.

- Lines of a page (``lines="A-B"``, numbered as a read or a search shows them) are taken out of the page.
  The call also says what it expects those lines to hold (``expect``): a page that changed since it was
  read has other lines at those numbers, and then nothing is taken out. The page as it stood goes to the
  archive first, and the page's ``## Update record`` gets one ``removed "…"`` line for each statement
  taken out, with the owner's words. A record trim keeps such a line whatever its age, so a later run
  does not add back what the owner took out.
- A whole leaf (no ``lines``) stays where it is with ``status: retracted``, and its record says so in the
  owner's words. Its lines stop counting toward its subject's level.

Either way the move log gets a ``retract`` line. The search index forgets the page before the page is
written and takes it in again after (``search.replace_pages``), so no search answers from the page as it
stood: a search returns what was retracted only with ``include_history``, marked ``retracted``.
A raw lane and a daily page keep their bytes and are never retracted from.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Final, NoReturn

from . import layout, record, search
from .credentials import shown
from .errors import MemoryForestError
from .locking import LockToken
from .model import RECORD_SECTION, EntryLine, Page, RecordLine, UpLink, fence_step, parse_page, split_line_ending
from .plan import Plan, run, with_field

OPERATION: Final[str] = "retract"
ARCHIVE_REASON: Final[str] = "retraction"
STATUS_KEY: Final[str] = "status"
INDEX_WAIT_SECONDS: Final[float] = 10.0
# The lists the tools keep (the derived lists and the registry). A line of one changes by the tool that
# keeps it, never by a retraction.
KEPT_SECTIONS: Final[frozenset[str]] = frozenset({"leaves", "pointers", "branches", "trees", "agents", "subjects"})
_BUILD_COMMAND: Final[str] = "forest index build"
_SUB_HEADING_RE: Final[re.Pattern[str]] = re.compile(r"#{3,6}[ \t]+")
_LIST_MARK_RE: Final[re.Pattern[str]] = re.compile(r"[ \t]*(?:[-*+]|\d+[.)])[ \t]+")


@dataclass(frozen=True, slots=True)
class _Line:
    """One line of a page: its number in the file and its place in the parsed page."""

    number: int
    raw: str
    where: str  # "frontmatter", "head", "heading" or "body"
    section: int | None = None
    index: int | None = None

    @property
    def text(self) -> str:
        return split_line_ending(self.raw)[0]

    @property
    def blank(self) -> bool:
        return not self.text.strip()

    @property
    def indent(self) -> int:
        return len(self.text) - len(self.text.lstrip(" \t"))


def _numbered(page: Page) -> list[_Line]:
    """Every line of the page in file order, numbered from 1 as ``forest read`` numbers them."""
    found: list[_Line] = []

    def add(raw: str, where: str, section: int | None = None, index: int | None = None) -> None:
        found.append(_Line(len(found) + 1, raw, where, section, index))

    if page.frontmatter is not None:
        for raw in page.frontmatter.render().splitlines(keepends=True):
            add(raw, "frontmatter")
    for index, raw in enumerate(page.head):
        add(raw, "head", None, index)
    for number, section in enumerate(page.sections):
        add(section.heading_line, "heading", number)
        for index, raw in enumerate(section.lines):
            add(raw, "body", number, index)
    return found


def _owner_reason(plan: Plan, reason: str | None) -> str:
    """The reason in one line. It gives the owner's words, which make the record line one a trim keeps."""
    why = " ".join(str(reason or plan.why or "").split())
    if not why:
        raise MemoryForestError("reason_missing", "A retraction needs a reason that gives the owner's words.")
    if not record.carries_owner_words(why, config=plan.config):
        raise MemoryForestError(
            "reason_missing",
            "A retraction is made at the owner's word: the reason names the owner and quotes what the owner said.",
            details={"owner_names": list(record.owner_word_names(plan.config))},
        )
    return why


def _target(plan: Plan, path: str) -> str:
    target = layout.normalize(path)
    if not layout.classify(target).in_forest:
        raise MemoryForestError(
            "path_not_in_forest",
            "Only a page of the four forest layers is retracted from; a lane keeps its bytes.",
            details={"path": target},
        )
    if not plan.exists(target):
        raise MemoryForestError("page_missing", "There is no such page in the forest.", details={"path": target})
    return target


def _refuse_lines(message: str, target: str, lines: tuple[int, int]) -> NoReturn:
    raise MemoryForestError("arguments_invalid", message, details={"lines": f"{lines[0]}-{lines[1]}", "path": target})


def _place_in_section(raws: Sequence[str], index: int) -> tuple[bool, str]:
    """Whether line ``index`` of a section stands in a fenced block, and the sub-heading it stands under."""
    fence: tuple[str, int] | None = None
    under = ""
    for raw in raws[:index]:
        text = split_line_ending(raw)[0]
        was, fence = fence, fence_step(text.lstrip(" \t"), fence)
        if was is None and fence is None and (found := _SUB_HEADING_RE.match(text)):
            under = text[found.end():].strip()
    return fence is not None, under


def _without_opening_mark(words: str) -> str:
    """Strip a list marker only at the start, never punctuation inside the text."""
    mark = _LIST_MARK_RE.match(words)
    return words[mark.end():] if mark else words


def _list_openings(lines: list[_Line]) -> set[int]:
    """Recognize ordered markers conservatively; a year in a wrapped sentence is text."""
    openings: set[int] = set()
    ordered: dict[int, str] = {}
    previous: _Line | None = None
    for line in lines:
        same_block = previous is not None and (line.where, line.section) == (previous.where, previous.section)
        starts_block = not same_block or previous is None or previous.blank
        if not same_block:
            ordered.clear()
        if line.blank:
            # A blank line may lead to another paragraph within the item.
            previous = line
            continue
        depth = line.indent
        ordered = {indent: delimiter for indent, delimiter in ordered.items() if indent <= depth}
        marker = _LIST_MARK_RE.match(line.text)
        token = marker.group().strip() if marker else ""
        if token in ("-", "*", "+"):
            openings.add(line.number)
            ordered.pop(depth, None)
        elif token and token[0].isdigit() and len(token) <= 10:
            number, delimiter = int(token[:-1]), token[-1]
            # A retraction can leave a numbering gap. Same-indent items of the same
            # kind remain siblings regardless of their number.
            if starts_block or number == 1 or ordered.get(depth) == delimiter:
                openings.add(line.number)
                ordered[depth] = delimiter
        elif starts_block:
            # Unindented prose after a gap ends the list at that indent; an indented
            # paragraph keeps the enclosing list active.
            ordered.pop(depth, None)
        previous = line
    return openings


def _statement(lines: list[_Line], openings: set[int]) -> str:
    """One statement as a record line quotes it, without its actual opening marker."""
    words = " ".join(" ".join(line.text.split()) for line in lines)
    return _without_opening_mark(words) if lines[0].number in openings else words


def _opens(line: _Line, previous: _Line | None, floor: int, openings: set[int]) -> bool:
    """Whether this is a new statement at the selected range's shallowest indent."""
    if previous is None or (line.where, line.section) != (previous.where, previous.section):
        return True
    if line.indent > floor:
        return False
    return line.number in openings or line.number != previous.number + 1


def _without(raws: list[str], gone: set[int | None]) -> list[str]:
    """The lines that stay. Where a run of lines went from between two empty lines, one empty line stays."""
    kept: list[str] = []
    after_gap = False
    for index, raw in enumerate(raws):
        if index in gone:
            after_gap = True
            continue
        if after_gap and not raw.strip() and kept and not kept[-1].strip():
            after_gap = False
            continue
        after_gap = False
        kept.append(raw)
    return kept


def _expected(expect: Iterable[str] | None, *, by_line: bool = False) -> list[str]:
    """Normalize each argument, preserving line boundaries for selected-line checks."""
    if isinstance(expect, str):
        expect = [expect]
    parts = (part for item in expect or () for part in (str(item).splitlines() if by_line else [str(item)]))
    return [words for words in (" ".join(part.split()) for part in parts) if words]


def _check_expected(
    plan: Plan, target: str, expected: Sequence[str], held: Iterable[str], span: str | None,
    *, opening_marks: Sequence[bool] = (),
) -> None:
    """Refuse unless what is about to be retracted says each expected text, as a read shows it.

    The plan is made under the writer lock, so the text checked here is the text the retraction takes.
    """
    visible = [" ".join(str(shown(text, config=plan.config)).split()) for text in held]
    said = " ".join(visible)
    if span is not None:
        # Only actual source markers may be omitted. Never strip a number, dash or
        # other characters from the caller's version: a changed marker must not pass.
        literal = " ".join(expected)
        unmarked = [_without_opening_mark(line) if marked else line
                    for line, marked in zip(visible, opening_marks, strict=True)]
        first_unmarked = " ".join([unmarked[0], *visible[1:]])
        copied_by_line = len(expected) == len(visible) and all(
            part in (source, without_mark)
            for part, source, without_mark in zip(expected, visible, unmarked, strict=True)
        )
        matches = copied_by_line or literal in (said, " ".join(unmarked), first_unmarked)
        missing = [] if matches else list(expected)
    else:
        missing = [words for words in expected if words not in said]
    if not missing:
        return
    details: dict[str, Any] = {"expected": missing, "path": target}
    if span is not None:
        details["lines"] = span
        message = ("Those lines do not exactly match what was expected, so nothing was retracted. "
                   "Read the page again and give the complete text of the lines, including continuations.")
    else:
        message = "The leaf does not say what was expected, so nothing was retracted. Read the page again."
    raise MemoryForestError("retract_lines_changed", message, details=details)


def _retract_lines(plan: Plan, target: str, lines: tuple[int, int], why: str, expected: Sequence[str]) -> dict[str, Any]:
    if not expected:
        raise MemoryForestError(
            "arguments_invalid",
            "A retraction by lines also says what those lines hold (--expect), so that lines that moved since "
            "the page was read are not taken out in their place.",
            details={"lines": f"{lines[0]}-{lines[1]}", "path": target},
        )
    text = plan.read(target)
    page = parse_page(text)
    numbered = _numbered(page)
    openings = _list_openings(numbered)
    start, end = lines
    if start > len(numbered):
        raise MemoryForestError(
            "read_lines_empty",
            "Those lines fall outside the page.",
            details={"lines": f"{start}-{end}", "path": target, "page_lines": len(numbered)},
        )
    end = min(end, len(numbered))
    chosen = numbered[start - 1 : end]
    if all(line.blank for line in chosen):
        raise MemoryForestError(
            "read_lines_empty",
            "Those lines hold no text.",
            details={"lines": f"{start}-{end}", "path": target},
        )
    collection_page = layout.page_role(target) is layout.PageRole.COLLECTION_PAGE
    for line in chosen:
        if line.where == "frontmatter":
            _refuse_lines("Frontmatter is not retracted by its lines; a leaf is retracted whole without --lines.",
                          target, lines)
        if line.where == "heading":
            _refuse_lines("A heading is not retracted; name the lines under it.", target, lines)
        if line.blank:
            continue
        if line.where == "head" and line.text.startswith("# "):
            _refuse_lines("A page's title is not retracted; name the lines under it.", target, lines)
        if line.where == "body":
            section = page.sections[line.section or 0]
            if section.is_named(RECORD_SECTION):
                _refuse_lines("An update record is the page's history and is not retracted from.", target, lines)
            if section.heading.casefold() in KEPT_SECTIONS:
                _refuse_lines("That list is kept by the tools; a line of it changes with the page it names.",
                              target, lines)
            if UpLink.match(line.text) is not None:
                _refuse_lines("A page's up link is not retracted.", target, lines)
            fenced, under = _place_in_section(section.lines, line.index or 0)
            if not fenced and _SUB_HEADING_RE.match(line.text):
                _refuse_lines("A heading is not retracted; name the lines under it.", target, lines)
            if not fenced and under.casefold() == RECORD_SECTION.casefold():
                _refuse_lines("An update record is the page's history and is not retracted from.", target, lines)
            if collection_page and EntryLine.match(line.text) is not None:
                _refuse_lines("An entry's `- entry:` line is kept by the registry; a line of it changes with the "
                              "entry it names.", target, lines)
    # A list item can contain an indented paragraph after a blank line. Only
    # cross the gap when the following text still reaches its content column.
    floor = min(line.indent for line in chosen if not line.blank)
    last = chosen[-1]
    opening = next(line for line in reversed(chosen) if not line.blank and line.indent == floor)
    marker = _LIST_MARK_RE.match(opening.text) if opening.number in openings else None
    content_column = len(marker.group().expandtabs(4)) if marker else None
    gap = last.blank
    for following in numbered[end:]:
        if following.where != last.where or following.section != last.section:
            break
        if following.blank:
            if content_column is None:
                break
            gap = True
            continue
        if following.indent <= floor or (
            gap and (content_column is None or len(following.text[:following.indent].expandtabs(4)) < content_column)
        ):
            break
        if following.where == "body" and UpLink.match(following.text) is not None:
            _refuse_lines("A page's up link is not retracted.", target, lines)
        gap = False
        chosen.append(following)
    taken = [line for line in chosen if not line.blank]
    # One record line for each statement taken out.
    statements: list[list[_Line]] = []
    previous: _Line | None = None
    for line in taken:
        if _opens(line, previous, floor, openings):
            statements.append([line])
        else:
            statements[-1].append(line)
        previous = line
    _check_expected(plan, target, expected, (line.text for line in taken),
                    f"{taken[0].number}-{taken[-1].number}",
                    opening_marks=[line.number in openings for line in taken])
    plan.keep_copy(target, reason=ARCHIVE_REASON)
    gone = {(line.where, line.section, line.index) for line in taken}
    # Blank lines inside a withdrawn statement are part of it. Keep separators
    # between distinct statements so surrounding prose is not joined.
    for statement in statements:
        span = numbered[statement[0].number - 1:statement[-1].number]
        gone.update((line.where, line.section, line.index) for line in span if line.blank)
    page.head = _without(page.head, {index for where, _section, index in gone if where == "head"})
    for number, section in enumerate(page.sections):
        section.lines = _without(
            section.lines, {index for where, at, index in gone if where == "body" and at == number}
        )
    left = page.render()
    if left.endswith("\n\n") and not text.endswith("\n\n"):
        left = left.rstrip("\n") + "\n"
    plan.update(target, left)
    for statement in statements:
        first = statement[0]
        what = page.sections[first.section].heading if first.where == "body" and first.section is not None else (
            page.title or "The page"
        )
        line = RecordLine.make(plan.today, what, removed=_statement(statement, openings), why=why).render()
        if record.classify(line, config=plan.config) is not record.Kind.OWNER_WORDS:
            raise MemoryForestError(
                "reason_missing",
                "A retraction is made at the owner's word: the reason names the owner and quotes what the owner said.",
                details={"owner_names": list(record.owner_word_names(plan.config))},
            )
        plan.record(target, line)
    return {
        "lines": f"{taken[0].number}-{taken[-1].number}",
        "path": target,
        "retracted": len(statements),
        "whole": False,
    }


def _retract_leaf(plan: Plan, target: str, why: str, expected: Sequence[str]) -> dict[str, Any]:
    if layout.page_role(target) is not layout.PageRole.LEAF:
        raise MemoryForestError(
            "not_a_leaf",
            "Only a leaf is retracted whole; name the lines of another page with --lines.",
            details={"path": target},
        )
    text = plan.read(target)
    status, _pointer = search.page_status(parse_page(text))
    if status == search.RETRACTED:
        raise MemoryForestError("arguments_invalid", "The leaf is already retracted.", details={"path": target})
    if status == search.SUPERSEDED:
        raise MemoryForestError(
            "arguments_invalid",
            "The leaf is superseded: its successor holds what is current. Take a statement of it back with --lines.",
            details={"path": target},
        )
    if expected:
        _check_expected(plan, target, expected, text.splitlines(), None)
    plan.update(target, with_field(text, STATUS_KEY, search.RETRACTED))
    line = RecordLine.make(plan.today, f"`{STATUS_KEY}:`", was="", now=search.RETRACTED, why=why).render()
    if record.classify(line, config=plan.config) is not record.Kind.OWNER_WORDS:
        raise MemoryForestError(
            "reason_missing",
            "A retraction is made at the owner's word: the reason names the owner and quotes what the owner said.",
            details={"owner_names": list(record.owner_word_names(plan.config))},
        )
    plan.record(target, line)
    return {"path": target, "retracted": 1, "whole": True}


def retract(
    plan: Plan,
    path: str,
    *,
    reason: str | None = None,
    lines: str | None = None,
    expect: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Plan one retraction: lines of a page, or a leaf whole. Refuses before anything is planned.

    ``expect`` is what the caller read there: for lines it must match the complete selected text,
    in order (ignoring whitespace; actual opening list marks may be omitted). For a whole leaf it is an optional
    set of text fragments.
    """
    target = _target(plan, path)
    why = _owner_reason(plan, reason)
    if lines is not None and not str(lines).strip():
        # Only a call without lines retracts a leaf whole; an empty value is lines written other than A-B.
        raise MemoryForestError("read_lines", "Lines are written A-B, for example 4-12.")
    span = search.parse_lines(lines)
    expected = _expected(expect, by_line=span is not None)
    if span is None:
        result = _retract_leaf(plan, target, why, expected)
    else:
        result = _retract_lines(plan, target, span, why, expected)
    plan.log(OPERATION, target, None, why=why)
    plan.operations.append(f"{OPERATION} {target}" + ("" if span is None else f" lines {result['lines']}"))
    plan.settle()
    return result


def _pages(report: dict[str, Any]) -> list[str]:
    """The pages a plan's report says it writes, makes or removes."""
    return sorted({*report.get("changed", ()), *report.get("created", ()), *report.get("removed", ())})


def execute(
    root: str | os.PathLike[str],
    path: str,
    *,
    reason: str | None = None,
    lines: str | None = None,
    expect: Iterable[str] | None = None,
    dry_run: bool = False,
    lock: LockToken | str | None = None,
    today: str | None = None,
) -> dict[str, Any]:
    """Retract, with the search index kept from answering out of the page as it stood.

    The retraction is planned once without writing, so every refusal of the plan comes before the index
    is touched. Then, under the index lock, the index forgets the pages the plan writes, the plan is
    written (all of it or nothing), and the pages are indexed again. When the index lock is held or the
    index cannot forget the pages, the refusal says so and nothing is written.

    ``indexed`` says whether the index holds the page as retracted. When it does not, the index holds
    nothing of the page (a search does not find it, and ``forest index status`` lists it), ``reason`` names
    why and ``next`` the command that brings it in. A retraction that is written is never told as refused.
    """
    expected = expect if isinstance(expect, str) else tuple(expect or ())

    def planned(plan: Plan) -> dict[str, Any]:
        return retract(plan, path, reason=reason, lines=lines, expect=expected)

    preview = run(root, planned, dry_run=True, today=today)
    if dry_run:
        return preview
    pages = _pages(preview)

    def forgotten_only(plan: Plan) -> dict[str, Any]:
        result = planned(plan)
        plan.finish()
        beyond = sorted(set(_pages(plan.report())) - set(pages))
        if beyond:
            # The forest changed since the index forgot the pages of the first plan: nothing is written.
            raise MemoryForestError(
                "page_changed_meanwhile", "A page changed on disk while the plan was made.",
                details={"path": beyond[0]},
            )
        return result

    report, index = search.replace_pages(
        root, pages, lambda: run(root, forgotten_only, lock=lock, today=today), wait_seconds=INDEX_WAIT_SECONDS
    )
    report["indexed"] = bool(index.get("indexed"))
    if not report["indexed"]:
        report["reason"] = str(index.get("reason") or "index_busy")
        report["next"] = str(index.get("command") or _BUILD_COMMAND)
    return report
