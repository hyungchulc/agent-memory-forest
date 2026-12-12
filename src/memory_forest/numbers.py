"""Account and identity numbers, and a person's phone number (contract, section 4).

A bank account number, an IBAN, a card number and a person's phone number
are kept with their middle starred: the first three and the last four
characters stay. A national identity number loses the trailing characters its
format names. What makes a number one of these:

- an IBAN: two letters, two check digits and up to 30 letters and digits whose
  ISO 7064 mod-97 check holds, whatever the country letters. Typed with a lower-case
  letter it is one only after the word IBAN or an account word: the lower-case shape
  is also the shape of a random id of hexadecimal digits, and one such id in some
  1,700 passes the check;
- a card number: 13 to 19 digits whose Luhn check digit holds, unless a
  reference word (``numbers.reference_words``: an order, a parcel, …) stands
  closer before it than any account word;
- an account number: 8 to 34 digits with an account word or a bank's name
  (``numbers.account_words``) shortly before it on the same line, and no
  reference word closer;
- an identity number: a shape of ``numbers.identity_formats`` whose leading
  digits read as a birth date (``YYYYMMDD`` or ``YYMMDD``) or that follows an
  identity word (``numbers.identity_words``);
- a phone number: the international form, a plus sign and 8 to 15 digits with
  spaces, hyphens, dots or parentheses between groups, always; a national form
  only through ``numbers.phone_patterns``. A number that a ``numbers.keep_whole``
  pattern matches is a company's or a service's line and stays whole.

A date, an amount, a number inside a URL and a number already starred stay as
they are. ``find_numbers`` never returns the digits to a caller that prints:
reports name the line and the kind only.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from typing import Any, Final

from . import archive as forest_archive
from . import layout
from .config import Config, load_config
from .errors import MemoryForestError
from .locking import LockToken, atomic_write, writer_lock
from .safety import require_real_root
from .view import read_text


STAR_REASON: Final[str] = "number-starring"
KEEP_HEAD: Final[int] = 3
KEEP_TAIL: Final[int] = 4
# How far before a number (in characters, on its line) a word that marks it is read.
WORD_WINDOW: Final[int] = 32
ACCOUNT_MIN_DIGITS: Final[int] = 8
ACCOUNT_MAX_DIGITS: Final[int] = 34
KINDS: Final[tuple[str, ...]] = ("account", "iban", "card", "identity", "phone")
# The word that, with ``numbers.account_words``, lets a number typed in lower case be read as an IBAN.
IBAN_WORDS: Final[tuple[str, ...]] = ("iban",)

# What an address is: a scheme, ``://`` and what follows up to white space. ``url_spans`` finds exactly what
# this pattern finds, in one pass: the pattern tried at every letter of a long word reads the rest of the word
# each time, which is quadratic in the length of a turn.
_URL_RE: Final[re.Pattern[str]] = re.compile(r"[a-z][a-z0-9+.-]*://\S+", re.IGNORECASE)
_SEPARATOR_RE: Final[re.Pattern[str]] = re.compile(r"://")
_SPACE_RE: Final[re.Pattern[str]] = re.compile(r"\s")
_IBAN_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9*])[A-Za-z]{2}[0-9]{2}(?: ?[A-Za-z0-9]{4}){2,7}(?: ?[A-Za-z0-9]{1,3})?(?![A-Za-z0-9*])"
)
_PHONE_RE: Final[re.Pattern[str]] = re.compile(r"(?<![\w*+])\+\(?[0-9][0-9 ().-]*[0-9](?![\w*])")
# A colon or a comma beside a number shuts it out only where a digit stands on the colon's or comma's other
# side (a time, an amount): ``card:4111…``, a row of a CSV file and ``… 1111: declined`` are numbers.
_RUN_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![\w*./+-])(?<![0-9][:,])[0-9]+(?:[ .-][0-9]+)*(?![\w*])(?!:[0-9])"
)
_GROUP_RE: Final[re.Pattern[str]] = re.compile(r"[0-9]+")
_DATE_RE: Final[re.Pattern[str]] = re.compile(r"[0-9]{4}[-./][0-9]{2}[-./][0-9]{2}")
# A date written after a phone number, with white space between them: the plus form reads on through its digits.
_DATE_AFTER_RE: Final[re.Pattern[str]] = re.compile(
    r"[ ]+[0-9]{4}([-./])(?:0[1-9]|1[0-2])\1(?:0[1-9]|[12][0-9]|3[01])(?![0-9])"
)


@dataclass(frozen=True, slots=True)
class NumberSpan:
    """One number written in full: where it is, what kind it is, and how it is written starred."""

    start: int
    end: int
    kind: str
    starred: str

    def line(self, text: str) -> int:
        return text.count("\n", 0, self.start) + 1


def _digits(text: str) -> str:
    return "".join(character for character in text if character.isdigit())


def _date_after(text: str, start: int, end: int) -> re.Match[str] | None:
    """The first date that begins inside ``text[start:end]`` after white space, or None. Only the first space
    of each run of spaces in that stretch is tried, so neither a page of long numbers nor a long run of spaces
    is read once for each of its characters."""
    at = text.find(" ", start, end)
    while at != -1:
        found = _DATE_AFTER_RE.match(text, at)
        if found is not None:
            return found
        while at < end and text[at] == " ":
            at += 1
        at = text.find(" ", at, end)
    return None


def star_middle(text: str, *, head: int = KEEP_HEAD, tail: int = KEEP_TAIL) -> str:
    """``text`` with every letter and digit starred except the first ``head`` and last ``tail``.

    A leading plus sign counts as one of the first characters; spaces, hyphens,
    dots and parentheses stay where they are.
    """
    positions = [index for index, character in enumerate(text) if character.isalnum() or character == "+"]
    hidden = set(positions[head : max(head, len(positions) - tail)])
    return "".join("*" if index in hidden else character for index, character in enumerate(text))


def names_a_number(text: str) -> bool:
    """Whether a name or an id is nothing but a number of seven or more digits (a contact saved under its
    phone number): digits, with spaces, hyphens, dots, parentheses and a leading plus between them."""
    value = str(text).strip()
    if value.startswith("+"):
        value = value[1:]
    compact = re.sub(r"[ .()\-]", "", value)
    return len(compact) >= 7 and compact.isdigit()


def luhn_holds(digits: str) -> bool:
    total = 0
    for position, character in enumerate(reversed(digits)):
        value = int(character)
        if position % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return bool(digits) and total % 10 == 0


def iban_holds(text: str) -> bool:
    compact = text.replace(" ", "")
    if not 15 <= len(compact) <= 34:
        return False
    moved = compact[4:] + compact[:4]
    number = "".join(str(int(character, 36)) for character in moved)
    return int(number) % 97 == 1


def _reads_as_birth_date(digits: str) -> bool:
    for width, century in ((8, None), (6, 1900), (6, 2000)):
        if len(digits) < width:
            continue
        head = digits[:width]
        try:
            if width == 8:
                date(int(head[:4]), int(head[4:6]), int(head[6:8]))
            else:
                date(century + int(head[:2]), int(head[2:4]), int(head[4:6]))
        except ValueError:
            continue
        return True
    return False


@lru_cache(maxsize=64)
def _word_re(words: tuple[str, ...]) -> re.Pattern[str] | None:
    forms = sorted({word.strip() for word in words if word.strip()}, key=len, reverse=True)
    if not forms:
        return None
    return re.compile(r"(?<!\w)(?:" + "|".join(re.escape(word) for word in forms) + r")(?!\w)", re.IGNORECASE)


def _nearest_word(text: str, start: int, words: tuple[str, ...]) -> int | None:
    """How many characters before ``start`` the nearest of ``words`` ends, on the same line and in the window."""
    pattern = _word_re(words)
    if pattern is None:
        return None
    line_start = text.rfind("\n", 0, start) + 1
    window_start = max(line_start, start - WORD_WINDOW - 40)
    nearest = None
    for found in pattern.finditer(text, window_start, start):
        distance = start - found.end()
        if distance <= WORD_WINDOW:
            nearest = distance
    return nearest


def _closer(marking: int | None, reference: int | None) -> bool:
    """Whether a marking word stands before a number and no reference word stands closer to it."""
    return marking is not None and (reference is None or marking < reference)


@lru_cache(maxsize=64)
def _patterns(values: tuple[str, ...]) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(value) for value in values)


def _keep_whole(number: str, config: Config) -> bool:
    compact = "".join(character for character in number if character.isdigit() or character == "+")
    return any(
        pattern.search(number) or pattern.search(compact) for pattern in _patterns(config.numbers.keep_whole)
    )


@lru_cache(maxsize=1)
def url_character_classes() -> tuple[frozenset[str], frozenset[str], frozenset[str]]:
    """The pattern's first, continuing and excluded tail characters, over all Unicode.

    Ask the actual classes, with the pattern's flags. In particular IGNORECASE
    on [a-z] is broader than ASCII. Store the complement of the tail class,
    which is small, rather than a set containing nearly all Unicode.
    """
    first, continuing, tail = re.findall(r"\[[^]]+\]|\\[sS]", _URL_RE.pattern)
    unicode = "".join(map(chr, range(0x110000)))
    return tuple(frozenset(match.group() for match in re.finditer(pattern, unicode, _URL_RE.flags | re.DOTALL))
                 for pattern in (first, continuing, f"(?!{tail})."))


def url_spans(text: str) -> list[tuple[int, int]]:
    """The spans ``_URL_RE.finditer`` gives, in time linear in the text: each ``://`` is looked at once."""
    spans: list[tuple[int, int]] = []
    first, continuing, excluded = url_character_classes()
    end = 0
    for found in _SEPARATOR_RE.finditer(text):
        separator = found.start()
        start = separator
        while start > end and text[start - 1] in continuing:
            start -= 1
        while start < separator and text[start] not in first:
            start += 1
        after = found.end()
        if start == separator or after >= len(text) or text[after] in excluded:
            continue
        space = _SPACE_RE.search(text, after)
        end = len(text) if space is None else space.start()
        spans.append((start, end))
    return spans


def find_numbers(text: str, *, config: Config) -> list[NumberSpan]:
    """Every number of the kinds above that ``text`` writes in full, in the order they appear."""
    taken: list[tuple[int, int]] = url_spans(text)
    spans: list[NumberSpan] = []

    def free(start: int, end: int) -> bool:
        return all(end <= left or start >= right for left, right in taken)

    def add(start: int, end: int, kind: str | None, starred: str = "") -> None:
        taken.append((start, end))
        if kind is not None:
            spans.append(NumberSpan(start, end, kind, starred))

    numbers = config.numbers
    phone_candidates = [(found.start(), found.end(), 8, 15) for found in _PHONE_RE.finditer(text)]
    for pattern in _patterns(numbers.phone_patterns):
        phone_candidates += [(found.start(), found.end(), 1, 99) for found in pattern.finditer(text)]
    for start, end, least, most in sorted(phone_candidates):
        written = text[start:end]
        dated = _date_after(text, start, end) if len(_digits(written)) > most else None
        if dated is not None:
            # ``+64 21 555 0199 2051-03-02``: the date is no part of the number, and it stays as it is.
            end = dated.start()
            written = text[start:end]
        if not free(start, end) or "*" in written or not least <= len(_digits(written)) <= most:
            continue
        add(start, end, None if _keep_whole(written, config) else "phone", star_middle(written))

    for found in _IBAN_RE.finditer(text):
        # The pattern is greedy: a word or a number after the IBAN (``BIC``, ``EUR``, a year) can be read as its
        # last group. The check digits decide, so the trailing groups are given up one at a time.
        written = found.group()
        named = _closer(_nearest_word(text, found.start(), IBAN_WORDS + numbers.account_words),
                        _nearest_word(text, found.start(), numbers.reference_words))
        while written:
            end = found.start() + len(written)
            # In lower case the pattern also fits a turn's random id: there the word before it decides.
            if (free(found.start(), end) and iban_holds(written.upper())
                    and (named or written == written.upper())):
                add(found.start(), end, "iban", star_middle(written))
                break
            written = written[: written.rfind(" ")] if " " in written else ""

    for form in numbers.identity_formats:
        for found in form.pattern().finditer(text):
            if not free(*found.span()):
                continue
            by_word = _nearest_word(text, found.start(), numbers.identity_words) is not None
            if by_word or _reads_as_birth_date(_digits(found.group())):
                add(*found.span(), "identity", form.mask(found.group()))

    for found in _RUN_RE.finditer(text):
        start, end = found.span()
        written = found.group()
        digits = _digits(written)
        if not free(start, end) or _DATE_RE.fullmatch(written):
            continue
        account = _nearest_word(text, start, numbers.account_words)
        reference = _nearest_word(text, start, numbers.reference_words)
        if 13 <= len(digits) <= 19 and luhn_holds(digits) and (reference is None or _closer(account, reference)):
            add(start, end, "card", star_middle(written))
        elif ACCOUNT_MIN_DIGITS <= len(digits) <= ACCOUNT_MAX_DIGITS and _closer(account, reference):
            add(start, end, "account", star_middle(written))
        elif reference is None or _closer(account, reference):
            # A card number with another number after it (its expiry, a date, a count) or before it is one
            # run to the pattern: look for the card among the run's leading and trailing groups.
            groups = [group.span() for group in _GROUP_RE.finditer(written)]
            cuts = [(groups[0][0], groups[last][1]) for last in range(len(groups) - 2, -1, -1)]
            cuts += [(groups[first][0], groups[-1][1]) for first in range(1, len(groups))]
            for left, right in cuts:
                part = written[left:right]
                if 13 <= len(_digits(part)) <= 19 and luhn_holds(_digits(part)) and not _DATE_RE.fullmatch(part):
                    add(start + left, start + right, "card", star_middle(part))
                    break
    return sorted(spans, key=lambda span: span.start)


def star_numbers(text: str, *, config: Config) -> tuple[str, Counter[str]]:
    """``text`` with every number of ``find_numbers`` starred, and how many of each kind there were."""
    spans = find_numbers(text, config=config)
    pieces: list[str] = []
    cursor = 0
    for span in spans:
        pieces.append(text[cursor : span.start])
        pieces.append(span.starred)
        cursor = span.end
    pieces.append(text[cursor:])
    return "".join(pieces), Counter(span.kind for span in spans)


def star_shown(value: Any, *, config: Config) -> Any:
    """What a tool shows (a text, or the strings of a JSON-like value), with every number of ``find_numbers``
    starred: the read path stars what it shows as the write path stars what it writes."""
    if isinstance(value, str):
        return star_numbers(value, config=config)[0]
    if isinstance(value, dict):
        return {key: star_shown(item, config=config) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [star_shown(item, config=config) for item in value]
    return value


# ─────────────────────────────── pages ───────────────────────────────


@dataclass(slots=True)
class PageNumbers:
    path: str
    lines: list[int]
    kinds: dict[str, int]
    written: bool = False
    archive_path: str | None = None

    @property
    def count(self) -> int:
        return sum(self.kinds.values())

    def as_dict(self) -> dict[str, Any]:
        return {
            "archive": self.archive_path,
            "count": self.count,
            "kinds": self.kinds,
            "lines": self.lines,
            "path": self.path,
            "written": self.written,
        }


def _chosen(root: Any, paths: Iterable[str], all_pages: bool) -> list[str]:
    chosen = [layout.normalize(path) for path in paths]
    for path in chosen:
        if not layout.classify(path).in_forest:
            raise MemoryForestError("numbers_path_invalid", "Only pages of the four forest layers are starred.",
                                    details={"path": path})
    if all_pages or not chosen:
        chosen += [path for path in layout.iter_pages(root) if path not in chosen]
    return chosen


def page_numbers(text: str, path: str, *, config: Config) -> PageNumbers | None:
    spans = find_numbers(text, config=config)
    if not spans:
        return None
    return PageNumbers(
        path=path,
        lines=sorted({span.line(text) for span in spans}),
        kinds=dict(sorted(Counter(span.kind for span in spans).items())),
    )


def check(
    root: str | os.PathLike[str], paths: Iterable[str] = (), *, all_pages: bool = False, config: Config | None = None
) -> list[PageNumbers]:
    """The pages that write a number in full (every page when none is named): lines and kinds, never digits."""
    safe_root = require_real_root(root)
    settings = config if config is not None else load_config(safe_root)
    found = []
    for path in _chosen(safe_root, paths, all_pages):
        item = page_numbers(read_text(layout.resolve(safe_root, path, must_exist=True)), path, config=settings)
        if item is not None:
            found.append(item)
    return found


def star(
    root: str | os.PathLike[str],
    paths: Iterable[str] = (),
    *,
    all_pages: bool = False,
    config: Config | None = None,
    dry_run: bool = False,
    lock: LockToken | str | None = None,
) -> list[PageNumbers]:
    """Star the numbers written in full on the named pages (every page when none is named).

    Each page is archived first (a kept copy with the reason
    ``number-starring``, the receipt of the change) and then written whole; no
    record line is added, since no statement of the page changes.
    """
    safe_root = require_real_root(root)
    settings = config if config is not None else load_config(safe_root)
    found = check(safe_root, paths, all_pages=all_pages, config=settings)
    if dry_run or not found:
        return found
    with writer_lock(safe_root, token=lock, label="numbers star") as held:
        for item in found:
            target = layout.resolve(safe_root, item.path, must_exist=True)
            text = read_text(target)
            new_text, _counts = star_numbers(text, config=settings)
            if find_numbers(new_text, config=settings):
                raise MemoryForestError("numbers_star_incomplete", "A number would still stand in full; not written.",
                                        details={"path": item.path})
            entry = forest_archive.put(safe_root, item.path, reason=STAR_REASON, keep=True, lock=held)
            if read_text(target) != text:
                raise MemoryForestError("numbers_page_changed", "The page changed while it was archived; not written.",
                                        details={"path": item.path})
            atomic_write(target, new_text.encode("utf-8", "surrogateescape"))
            item.written = True
            item.archive_path = entry.archive_path
    return found


__all__ = [
    "KINDS",
    "NumberSpan",
    "PageNumbers",
    "check",
    "find_numbers",
    "iban_holds",
    "luhn_holds",
    "names_a_number",
    "star",
    "star_middle",
    "star_numbers",
    "star_shown",
]
