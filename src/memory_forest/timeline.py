"""Time phrases and ``forest timeline`` (design, section 9).

A phrase is a row in a language table. English is built in. Another language
is a JSON file under ``memory_forest/phrases/``; Korean ships as the example.
A forest adds or replaces a table with a JSON file in ``.forest/phrases/``,
without editing the installed package. The package tables are the default.
The matcher only knows the table's slots (a number, a unit, a day part, a
date). It has no sentences of its own.

A day-part phrase is judged in each entry's own time zone, so "yesterday
evening" is that entry's local evening. A duration is one window of instants.
A raw-lane turn is included whether or not a daily block or a leaf has filed
it yet.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import PurePath as Path
from typing import Any
from zoneinfo import ZoneInfo

from . import layout, system
from .collections import TIMELINE, entry_name, owner_of
from .config import Config, load_config
from .errors import MemoryForestError
from .model import RECORD_SECTION, Exclusion, RecordPointerLine, TimelineLine
from .safety import require_real_root
from .scope import for_reader
from . import registry as registry_mod
from . import record as record_mod
from . import search


_PHRASE_DIR = Path(__file__).parent / "phrases"
_RANGE_RE = re.compile(
    r"^(?P<a>\d{4}-\d{2}-\d{2})(?:[T ](?P<a_time>\d{2}:\d{2}))?"
    r"(?:\.\.(?P<b>\d{4}-\d{2}-\d{2})(?:[T ](?P<b_time>\d{2}:\d{2}))?)?$"
)
_SLOT_RE = re.compile(r"\{[a-z0-9]+\}")

# English is data, not a branch in the matcher. The example file is Korean.
ENGLISH: dict[str, Any] = {
    "language": "en",
    "fold": True,
    "dayparts": {
        "morning": [5, 12],
        "afternoon": [12, 17],
        "evening": [17, 22],
        "night": [22, 5],
    },
    "units": {
        "minute": 60,
        "minutes": 60,
        "hour": 3600,
        "hours": 3600,
        "day": 86400,
        "days": 86400,
        "week": 604800,
        "weeks": 604800,
    },
    "numbers": {
        "twelve": 12,
        "eleven": 11,
        "ten": 10,
        "nine": 9,
        "eight": 8,
        "seven": 7,
        "six": 6,
        "five": 5,
        "four": 4,
        "three": 3,
        "two": 2,
        "one": 1,
        "a": 1,
        "an": 1,
    },
    "phrases": [
        {"pattern": "yesterday {daypart}", "use": "day", "day_shift": -1},
        {"pattern": "yesterday", "use": "day", "day_shift": -1},
        {"pattern": "today {daypart}", "use": "day", "day_shift": 0},
        {"pattern": "today", "use": "day", "day_shift": 0},
        {"pattern": "tomorrow {daypart}", "use": "day", "day_shift": 1},
        {"pattern": "tomorrow", "use": "day", "day_shift": 1},
        {"pattern": "this {daypart}", "use": "day", "day_shift": 0},
        {"pattern": "the last {n} {unit}", "use": "back"},
        {"pattern": "last {n} {unit}", "use": "back"},
        {"pattern": "from {date} to {date}", "use": "dates"},
        {"pattern": "{date} to {date}", "use": "dates"},
        {"pattern": "{date}", "use": "dates"},
    ],
}


@dataclass(frozen=True, slots=True)
class When:
    """A resolved phrase: an absolute window, or a local day in each entry's zone."""

    kind: str
    label: str
    start: datetime | None = None
    end: datetime | None = None
    day_shift: int = 0
    daypart: tuple[int, int] | None = None


@search._public
def languages(root: str | os.PathLike[str] | None = None) -> list[str]:
    """Language tags from the package, plus any table in the forest's ``.forest/phrases``."""
    return [str(table["language"]) for table in _tables(root)]


@search._public
def query(
    root: str | os.PathLike[str],
    phrase: str,
    *,
    reader: str | None = None,
    named: Iterable[str] = (),
    now: datetime | None = None,
    limit: int = 50,
    config: Config | None = None,
    source: str | None = None,
) -> dict[str, Any]:
    """What falls in ``phrase`` across the raw lanes, the daily pages and the forest."""
    safe = require_real_root(root)
    config = config or load_config(safe)
    _check_limit(limit)
    if source is not None:  # a source no lane of this reader has is refused before anything is brought in
        search.source_for(safe, for_reader(config, registry_mod.build(safe, config=config), reader, named=named,
                                           root=safe), source)
    stale = search.refresh_lanes_and_daily(safe)
    moment = _aware(now or datetime.now(config.zone), config.zone)
    when = resolve(phrase, config, moment, root=safe)
    payload = _collect(safe, config, reader, named, when, limit=limit, phrase=phrase.strip(), source=source)
    if stale:
        payload["stale"] = stale
    return payload


@search._public
def subject(
    root: str | os.PathLike[str],
    subject_id: str,
    *,
    reader: str | None = None,
    named: Iterable[str] = (),
    limit: int = 50,
    config: Config | None = None,
    source: str | None = None,
) -> dict[str, Any]:
    """The indexed sections whose subjects include ``subject_id``, in time order."""
    safe = require_real_root(root)
    config = config or load_config(safe)
    _check_limit(limit)
    built = registry_mod.build(safe, config=config)
    scope = for_reader(config, built, reader, named=named, root=safe)
    wanted = search.source_for(safe, scope, source)
    stale = search.refresh_lanes_and_daily(safe)

    def read(connection: sqlite3.Connection | None) -> dict[str, Any]:
        if connection is None:
            raise search.no_index_yet(safe)
        earliest = {
            int(row[0]): row[1]
            for row in connection.execute("SELECT unit_id, MIN(start_utc) FROM times GROUP BY unit_id")
        }
        pages: search._Pages = {}
        page_stamp: dict[str, str] = {}
        for row in connection.execute("SELECT * FROM units"):
            unit = search._row_dict(row)
            if subject_id not in unit["subjects"] or not search._visible(scope, unit["path"]):
                continue
            part = search._in_time_order(connection, unit)
            if part is None:
                continue
            stamp = earliest.get(int(row["id"])) or "9999"
            left_out = _left_out_times(connection, unit, part, _page_zone(row["page_zone"], config), config)
            if left_out:
                stamp = _earliest_shown(connection, int(row["id"]), left_out) or "9999"
            current = page_stamp.get(unit["path"])
            if current is None or stamp < current:
                page_stamp[unit["path"]] = stamp
            search._add_row(pages, unit, part, f"subject: {subject_id}", tier=0, score=0, scope=scope)
        for page in pages.values():
            _add_trimmed_changes(safe, page, subject_id, search._exclusion_of_page(connection, page["path"]))
        found = list(pages.values()) if wanted is None else search.narrow(safe, pages.values(), wanted)
        ranked = sorted(found, key=lambda item: (page_stamp.get(item["path"], "9999"), item["path"]))
        payload = search._envelope(scope, ranked[:limit], root=safe)
        payload["subject"] = subject_id
        if stale:
            payload["stale"] = stale
        if search.is_read_only(connection):
            payload["read_only"] = True
        return payload

    return search._checked_read(safe, read)


_Time = tuple[str, str, str]  # a row of the index's times: when it starts, when it ends, its zone


def _apart(unit: dict[str, Any], numbers: Iterable[int]) -> tuple[str, str]:
    """The lines of ``unit`` that have the given numbers, and its text without them."""
    first, wanted = unit["line_start"], set(numbers)
    lines = list(enumerate(unit["text"].split("\n"), first))
    return ("\n".join(line for number, line in lines if number in wanted),
            "\n".join(line for number, line in lines if number not in wanted))


def _times_of(text: str, zone: ZoneInfo | timezone, config: Config) -> Counter[_Time]:
    """The time of each dated line of ``text``, on a page of ``zone``, as the index holds a unit's times.
    Two lines of one time count twice; a month and the first instant of that month are two times."""
    return Counter((search._stamp(start), search._stamp(end), name)
                   for start, end, name in search._times_in(text, zone, config.zone))


def _left_out_times(connection: sqlite3.Connection, unit: dict[str, Any], part: dict[str, Any],
                    zone: ZoneInfo | timezone, config: Config) -> Counter[_Time]:
    """The times the index holds of ``unit`` for lines a timeline leaves out for an exclusion.

    They are the times of the unit's own lines (``before`` of ``part``). An entry of a collection page is dated
    by the lines of the page's Timeline that open with its name as well, so those of them that are left out
    count too: the entry is another unit than the line.
    """
    times: Counter[_Time] = Counter()
    if "before" in part:
        times += _times_of(_apart(unit, part["before"])[0], zone, config)
    if unit["kind"] != "entry" or search._exclusion_of_page(connection, unit["path"]) is None:
        return times
    units = [search._row_dict(row) for row in connection.execute(
        "SELECT * FROM units WHERE path = ? ORDER BY line_start, id", (unit["path"],))]
    names = [entry_name(item["heading"]) for item in units if item["kind"] == "entry"]
    for item in units:
        if item["heading"].casefold() == TIMELINE.casefold():
            shown = search._in_time_order(connection, item) or {}
            gone, _rest = _apart(item, shown.get("before", ()))
            named = [line for line in gone.split("\n") if owner_of(line, names) == entry_name(unit["heading"])]
            return times + _times_of("\n".join(named), zone, config)
    return times


def _earliest_shown(connection: sqlite3.Connection, unit_id: int, left_out: Counter[_Time]) -> str:
    """The earliest time of a unit without the times of the lines a timeline leaves out for an exclusion
    (``left_out``): a line that is not shown does not date its page. Empty when no time is left."""
    held = Counter((str(row[0]), str(row[1]), str(row[2])) for row in connection.execute(
        "SELECT start_utc, end_utc, zone FROM times WHERE unit_id = ?", (unit_id,)))
    return min((start for start, _end, _zone in (held - left_out).elements()), default="")


def _add_trimmed_changes(root: Path, page: dict[str, Any], subject_id: str, excluded: Exclusion | None) -> None:
    """The changes a record trim moved out of a page, as one more section of its record (contract, section
    4, Record trim): a subject's history stays whole after a trim. Only a page whose record names where its
    earlier lines are kept is read, and what the owner took back stays out, as on the page.

    So does a change from before the page's exclusion (``excluded``; contract, section 4, "Do not
    record"). A trimmed line has lost its place in the record, so its date decides: a change of the day of
    the exclusion or of an earlier day stays out. The exclusion is the one that stands in the page's record,
    as for the page's own lines. A ``not kept: …`` line without the owner's words is a run's note: once a
    trim has moved it off the page it cuts nothing, on the page or here.
    """
    held = number = None
    for section in page["sections"]:
        if section["kind"] != "section" or section["heading"].strip().casefold() != RECORD_SECTION.casefold():
            continue
        for offset, line in enumerate(section["text"].split("\n")):
            if RecordPointerLine.match(line.strip()) is not None:
                held, number = section, section["line_start"] + offset
                break
        if held is not None:
            break
    if held is None:
        return
    try:
        archived = record_mod.archived_record_lines(root, page["path"])
    except (MemoryForestError, OSError, system.Absent):
        return
    last = excluded.day if excluded is not None else ""
    kept = [line.render() for line in archived if line.removed is None and line.not_kept is None
            and not (line.was is not None and line.now is not None and line.date <= last)]
    if not kept:
        return
    page["sections"].append({
        "address": held["address"], "agent": "", "heading": held["heading"],
        "key": (held["address"], "trimmed", number), "kind": "section", "line_end": number, "line_start": number,
        "text": "\n".join(kept), "tree": held["tree"], "why": [f"subject: {subject_id}", "record history"],
    })


def _check_limit(limit: int) -> None:
    if limit < 1:
        raise MemoryForestError("search_limit", "The limit is at least 1.", details={"limit": limit})


@search._public
def resolve(
    phrase: str,
    config: Config,
    now: datetime,
    *,
    root: str | os.PathLike[str] | None = None,
) -> When:
    """The window ``phrase`` names, from the tables and the ``..`` range syntax."""
    text = " ".join(phrase.strip().split())
    if not text:
        raise MemoryForestError("time_phrase_empty", "The time phrase is empty.")
    ranged = _RANGE_RE.fullmatch(text)
    if ranged is not None:
        return _range_when(ranged, config.zone, text)
    tables = _tables(root)
    best: tuple[int, str, re.Match[str], dict[str, Any]] | None = None
    for table in tables:
        fold = bool(table.get("fold"))
        haystack = text.casefold() if fold else text
        for row in table["phrases"]:
            pattern = row["pattern"]
            expression = _compile(pattern, table, fold)
            matched = expression.fullmatch(haystack if fold else text)
            if matched is None:
                continue
            weight = len(pattern) + (2 if table["language"] == config.language else 0)
            if best is None or weight > best[0]:
                best = (weight, table["language"], matched, {**row, "table": table})
    if best is None:
        known = ", ".join(languages(root))
        raise MemoryForestError(
            "time_phrase_unknown",
            f"No time phrase matches {text!r}. The tables are: {known}. "
            "A range is written YYYY-MM-DD..YYYY-MM-DD.",
            details={"languages": known},
        )
    _weight, _language, matched, row = best
    return _from_row(row, matched, config.zone, now, text)


def _collect(
    root: Path,
    config: Config,
    reader: str | None,
    named: Iterable[str],
    when: When,
    *,
    limit: int,
    phrase: str,
    source: str | None = None,
) -> dict[str, Any]:
    built = registry_mod.build(root, config=config)
    scope = for_reader(config, built, reader, named=named, root=root)
    wanted = search.source_for(root, scope, source)
    def read(connection: sqlite3.Connection | None) -> dict[str, Any]:
        if connection is None:
            raise search.no_index_yet(root)
        pages: search._Pages = {}
        stamps: dict[str, str] = {}
        left_out: dict[int, Counter[_Time]] = {}
        rows = connection.execute(
            "SELECT units.*, times.start_utc, times.end_utc, times.zone AS time_zone "
            "FROM times JOIN units ON units.id = times.unit_id"
        ).fetchall()
        for row in rows:
            start = search._parse_stamp(row["start_utc"])
            end = search._parse_stamp(row["end_utc"])
            if not _in_when(start, end, row["time_zone"] or "UTC", when, config.zone):
                continue
            unit = search._row_dict(row)
            if not search._visible(scope, unit["path"]):
                continue
            page_zone = _page_zone(row["page_zone"], config)
            # The whole unit first: what the owner took back is told by its lines in the page.
            part = search._in_time_order(connection, unit)
            if part is None:
                continue
            # As if the lines left out for an exclusion were gone: the time of such a line neither brings a unit
            # in nor dates its page. A row of the index is one line's time, so one row goes for each such line,
            # told by the whole of its time: a shown line may start at the same instant.
            if int(row["id"]) not in left_out:
                left_out[int(row["id"])] = _left_out_times(connection, unit, part, page_zone, config)
            times, time = left_out[int(row["id"])], (row["start_utc"], row["end_utc"], row["time_zone"])
            if times[time] > 0:
                times[time] -= 1
                continue
            text = _apart(unit, part["before"])[1] if "before" in part else unit["text"]
            matched = bool(_matching_lines(text, when, config, page_zone))
            if matched:
                part = {**part, "text": "\n".join(_matching_lines(part["text"], when, config, page_zone))}
            if not part["text"].strip():
                continue
            why = f"time: {row['start_utc']} falls in {phrase}"
            search._add_row(pages, unit, part, why, tier=0, score=0, scope=scope)
            stamps.setdefault(unit["path"], row["start_utc"])
            if row["start_utc"] < stamps[unit["path"]]:
                stamps[unit["path"]] = row["start_utc"]
        found = list(pages.values()) if wanted is None else search.narrow(root, pages.values(), wanted)
        ordered = sorted(found, key=lambda item: stamps.get(item["path"], ""))[:limit]
        payload = search._envelope(scope, ordered, root=root)
        payload["phrase"] = phrase
        payload["when"] = _when_dict(when)
        if search.is_read_only(connection):
            payload["read_only"] = True
        return payload

    return search._checked_read(root, read)


def _matching_lines(
    text: str, when: When, config: Config, page_zone: ZoneInfo | timezone
) -> list[str]:
    """Timeline lines in ``text`` whose own zone falls in ``when``. Empty when the text has none."""
    found = []
    for line in text.splitlines():
        parsed = TimelineLine.match(line)
        if parsed is None:
            continue
        interval = search._timeline_interval(parsed, page_zone, config.zone)
        if interval is None:
            continue
        start, end, zone_name = interval
        if _in_when(start, end, zone_name, when, config.zone):
            found.append(line)
    return found


def _in_when(start: datetime, end: datetime, zone_name: str, when: When, forest_zone: ZoneInfo) -> bool:
    if when.kind == "absolute":
        assert when.start is not None and when.end is not None
        return start < when.end and end > when.start
    zone = _zone_from(zone_name, forest_zone)
    window_start, window_end = _local_window(when, zone)
    return start < window_end and end > window_start


def _local_window(when: When, zone: ZoneInfo | timezone) -> tuple[datetime, datetime]:
    """The local window stored on ``when`` was computed for a reference ``now``.

    A local phrase keeps the day shift and day part, and the reference instant,
    so each entry can place "yesterday" on its own calendar. The reference is
    ``when.start`` only as a carrier of ``now`` for kind ``local``: see
    ``_from_row``.
    """
    assert when.start is not None
    local_now = when.start.astimezone(zone)
    day = local_now.date() + timedelta(days=when.day_shift)
    if when.daypart is None:
        start = datetime(day.year, day.month, day.day, tzinfo=zone)
        return start, start + timedelta(days=1)
    start_hour, end_hour = when.daypart
    start = datetime(day.year, day.month, day.day, start_hour, tzinfo=zone)
    if end_hour <= start_hour:
        next_day = day + timedelta(days=1)
        stop = datetime(next_day.year, next_day.month, next_day.day, end_hour, tzinfo=zone)
    else:
        stop = datetime(day.year, day.month, day.day, end_hour, tzinfo=zone)
    return start, stop


def _from_row(
    row: dict[str, Any], matched: re.Match[str], zone: ZoneInfo, now: datetime, label: str
) -> When:
    use = row.get("use")
    table = row["table"]
    if use == "back":
        number = _number(matched.group("n"), table) if "n" in matched.groupdict() and matched.group("n") else 1
        seconds = number * int(table["units"][_key(matched.group("unit"), table["units"])])
        try:
            return When("absolute", label, now - timedelta(seconds=seconds), now)
        except OverflowError as exc:
            raise MemoryForestError("time_phrase_unknown", _PAST_THE_CALENDAR) from exc
    if use == "dates":
        groups = matched.groupdict()
        first = groups.get("date1") or ""
        second = groups.get("date2") or first
        start = _forest_day(first, zone, groups.get("time1"), end=False)
        stop = _forest_day(second, zone, groups.get("time2"), end=True)
        if stop <= start:
            raise MemoryForestError("time_phrase_unknown", "That date range ends before it starts.")
        return When("absolute", label, start, stop)
    if use == "day":
        daypart = None
        if matched.groupdict().get("daypart"):
            bounds = table["dayparts"][_key(matched.group("daypart"), table["dayparts"])]
            daypart = (int(bounds[0]), int(bounds[1]))
        return When("local", label, now, None, int(row.get("day_shift") or 0), daypart)
    raise MemoryForestError("time_phrase_unknown", "A phrase row names a use this matcher does not know.")


def _range_when(matched: re.Match[str], zone: ZoneInfo, label: str) -> When:
    start = _forest_day(matched["a"], zone, matched["a_time"], end=False)
    stop_day = matched["b"] or matched["a"]
    stop = _forest_day(stop_day, zone, matched["b_time"], end=matched["b_time"] is None and matched["a_time"] is None)
    if matched["a_time"] and not matched["b"]:
        hour, minute = (int(part) for part in matched["a_time"].split(":"))
        start = datetime(start.year, start.month, start.day, hour, minute, tzinfo=zone)
        stop = start + timedelta(microseconds=1)
    if stop <= start:
        raise MemoryForestError("time_phrase_unknown", "That date range ends before it starts.")
    return When("absolute", label, start, stop)


# A window that would begin before the year 1 or end after the year 9999 is a phrase the caller corrects.
_PAST_THE_CALENDAR = "That stretch of time reaches before the year 1 or past the year 9999."


def _forest_day(day: str, zone: ZoneInfo, clock: str | None, *, end: bool) -> datetime:
    year, month, date = (int(part) for part in day.split("-"))
    try:
        if clock:
            hour, minute = (int(part) for part in clock.split(":"))
            if hour > 23 or minute > 59:
                raise ValueError
            moment = datetime(year, month, date, hour, minute, tzinfo=zone)
            return moment + timedelta(microseconds=1) if end else moment
        start = datetime(year, month, date, tzinfo=zone)
    except ValueError as exc:
        raise MemoryForestError("time_phrase_unknown", "That date or time does not exist.") from exc
    try:
        return start + timedelta(days=1) if end else start
    except OverflowError as exc:
        raise MemoryForestError("time_phrase_unknown", _PAST_THE_CALENDAR) from exc


def _number(text: str, table: dict[str, Any]) -> int:
    if text.isdigit():
        return int(text)
    return int(table["numbers"][_key(text, table["numbers"])])


def _key(text: str, table: dict[str, Any]) -> str:
    if text in table:
        return text
    folded = text.casefold()
    for key in table:
        if key.casefold() == folded:
            return key
    return text


def _compile(pattern: str, table: dict[str, Any], fold: bool) -> re.Pattern[str]:
    parts = _SLOT_RE.split(pattern)
    slots = _SLOT_RE.findall(pattern)
    date_index = 0
    time_index = 0
    pieces = []
    for index, part in enumerate(parts):
        pieces.append(re.escape(part.casefold() if fold else part))
        if index >= len(slots):
            continue
        slot = slots[index]
        if slot == "{n}":
            words = sorted(table.get("numbers", {}), key=len, reverse=True)
            alt = "|".join(re.escape(word.casefold() if fold else word) for word in words)
            pieces.append(rf"(?P<n>{alt}|\d+)" if alt else r"(?P<n>\d+)")
        elif slot == "{unit}":
            words = sorted(table["units"], key=len, reverse=True)
            alt = "|".join(re.escape(word.casefold() if fold else word) for word in words)
            pieces.append(rf"(?P<unit>{alt})")
        elif slot == "{daypart}":
            words = sorted(table["dayparts"], key=len, reverse=True)
            alt = "|".join(re.escape(word.casefold() if fold else word) for word in words)
            pieces.append(rf"(?P<daypart>{alt})")
        elif slot == "{date}":
            date_index += 1
            pieces.append(rf"(?P<date{date_index}>\d{{4}}-\d{{2}}-\d{{2}})")
        elif slot == "{time}":
            time_index += 1
            pieces.append(rf"(?P<time{time_index}>\d{{2}}:\d{{2}})")
        else:
            raise MemoryForestError(
                "time_phrase_unknown",
                f"A phrase table uses a slot this matcher does not know: {slot}.",
            )
    flags = re.IGNORECASE if fold else 0
    return re.compile("^" + "".join(pieces) + "$", flags)


def _tables(root: str | os.PathLike[str] | None = None) -> list[dict[str, Any]]:
    tables = [ENGLISH, *_files()]
    if root is None:
        return tables
    extra = _forest_files(root)
    replaced = {str(table.get("language")) for table in extra}
    return [table for table in tables if str(table.get("language")) not in replaced] + extra


def _page_zone(name: str, config: Config) -> ZoneInfo | timezone:
    if not name:
        return config.zone
    return search._zone_of(name, config.zone, config.zone)


def _forest_files(root: str | os.PathLike[str]) -> list[dict[str, Any]]:
    """Phrase tables the forest added. A file for a language replaces the package table."""
    try:
        folder = layout.resolve(root, f"{layout.STATE_DIR}/phrases")
    except MemoryForestError:
        return []
    there = system.kind(folder)
    if there is None:
        return []
    if there != "folder":
        raise _damaged_table("phrases", f"the phrases folder is a {there}")
    found = []
    for entry in system.listing(folder):
        if not entry.name.endswith(".json"):
            continue
        if entry.kind != "file":
            raise _damaged_table(entry.name, f"it is a {entry.kind}, not a file")
        try:
            value = json.loads(system.read_text(entry.path))
        except (system.Link, system.NotAFile) as exc:
            raise _damaged_table(entry.name, f"it is a {exc.found or exc.kind}, not a file") from exc
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise _damaged_table(entry.name, "it is not JSON") from exc
        if not isinstance(value, dict) or not isinstance(value.get("language"), str) or not isinstance(value.get("phrases"), list):
            raise _damaged_table(entry.name, "it holds no language and phrases")
        found.append(value)
    return found


def _damaged_table(name: str, why: str) -> MemoryForestError:
    """A phrase table of the forest's own (or of the package) that cannot be used: the owner's file to mend."""
    return MemoryForestError(
        "time_phrase_table_invalid",
        f"The time-phrase table {name} cannot be used: {why}. The owner mends or removes it.",
        details={"table": name},
        next_step="report",
    )


def _files() -> list[dict[str, Any]]:
    # The package's own tables: an installer may leave the folder or a table as a link to its own store.
    folder = system.real_path(_PHRASE_DIR)
    if system.kind(folder) != "folder":
        return []
    found = []
    for entry in system.listing(folder):
        if not entry.name.endswith(".json"):
            continue
        try:
            value = json.loads(system.read_text(system.real_path(entry.path)))
        except (system.Link, system.NotAFile, UnicodeError, json.JSONDecodeError) as exc:
            raise _damaged_table(entry.name, "it is not a JSON file") from exc
        if not isinstance(value, dict) or "language" not in value or "phrases" not in value:
            raise _damaged_table(entry.name, "it holds no language and phrases")
        found.append(value)
    return found


def _zone_from(name: str, forest_zone: ZoneInfo) -> ZoneInfo | timezone:
    if name in {"UTC", "Z"}:
        return timezone.utc
    match = re.fullmatch(r"([+-])(\d{2}):(\d{2})", name)
    if match is not None:
        sign = 1 if match.group(1) == "+" else -1
        return timezone(sign * timedelta(hours=int(match.group(2)), minutes=int(match.group(3))))
    try:
        return system.timezone_info(name)
    except Exception:
        return forest_zone


def _aware(moment: datetime, zone: ZoneInfo) -> datetime:
    if moment.tzinfo is None:
        return moment.replace(tzinfo=zone)
    return moment


def _when_dict(when: When) -> dict[str, Any]:
    payload: dict[str, Any] = {"day_shift": when.day_shift, "kind": when.kind, "label": when.label}
    if when.daypart is not None:
        payload["daypart"] = list(when.daypart)
    if when.kind == "absolute" and when.start is not None and when.end is not None:
        payload["end"] = search._stamp(when.end)
        payload["start"] = search._stamp(when.start)
    return payload
