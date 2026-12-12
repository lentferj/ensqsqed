# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# ensqsqed is free software: you can redistribute it and/or modify it under the
# terms of the GNU General Public License as published by the Free Software
# Foundation, either version 2 of the License, or (at your option) any later
# version.
#
# ensqsqed is distributed in the hope that it will be useful, but WITHOUT ANY
# WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS
# FOR A PARTICULAR PURPOSE. See the GNU General Public License for more
# details.

"""The local settings cache: which port answered, which channel, and
where the backups live.

Now a binding of :class:`vinsynlib.config.Settings` rather than a second
copy of it. The behaviour, including the traps it is written around, is
the family's and lives in one place:

* A TOML boolean is not a channel. ``isinstance(True, int)`` is true, so a
  hand-edited ``channel = true`` used to come back as ``True``, pass every
  range check, and then ``0xC0 | True`` is MIDI channel 2 -- a wrong
  channel being not an error anywhere.
* Everything written is escaped. A port name is whatever ALSA reports, and
  a quote in one produces a file that is not TOML, which the writer then
  refuses to overwrite: a cache that never heals.
* Only :class:`OSError` is swallowed -- a read-only directory or a full
  disk, where forgetting a preference beats refusing to run.

What is added here is the name. One string decides what the one warning
message says, and it has to be right: several of these programs can be
open in one session, and a user who is told a file could not be parsed has
to be able to tell which one is unhappy.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from vinsynlib.config import DEFAULT_PATH, UNSET, Settings

__all__ = [
    "DEFAULT_BACKUP_ROOT",
    "DEFAULT_PATH",
    "load_backup_root",
    "load_channel",
    "save_channel",
    "load_last_port",
    "save_last_port",
    "load_last_recv_port",
    "save_last_recv_port",
    "load_port_pair",
    "save_ports",
    "load_device_id",
    "save_device_id",
    "load_ui_state",
    "save_ui_state",
    "settings",
]

#: Where the backup runs put their stamped directories.
#:
#: A backup run writes ``<stamp>/all_presets_dump.bin`` and the sidecars
#: beside it; the store assist reads the newest stamp under this root.
#: The location is the bench's own (``~/temp/sqr_backup``), and it is a
#: key in the settings file so a user whose backups live elsewhere can
#: say so without editing the program.
DEFAULT_BACKUP_ROOT = str(Path.home() / "temp" / "sqr_backup")

_settings = Settings("ensqsqed", DEFAULT_PATH)


def settings() -> Settings:
    """The module's own :class:`Settings` object.

    Exposed so a consumer (the shared library screen) can use the same
    owner as the application's other settings rather than constructing a
    second one. Do not create a second owner.
    """
    return _settings


#: Dotted ui-state keys this application shares with the shared library
#: screen. They must stay quoted scalars in the file: bare, TOML reads
#: ``library.autoplay`` as a table, so the toggle stops loading and the
#: next ui-state save is refused for holding tables.
_DOTTED_LIBRARY_KEYS = ("library.autopreview", "library.autoplay")

_BARE_DOTTED_LIBRARY_KEY = re.compile(
    r"^([ \t]*)("
    + "|".join(re.escape(key) for key in _DOTTED_LIBRARY_KEYS)
    + r")([ \t]*=)"
)


def _requote_dotted_library_keys(path: Optional[str] = None) -> None:
    """Quote any bare dotted library keys in the settings file.

    Reads the file as text (UTF-8, falling back to CP1252 the way the
    categories migration does) and, for each line whose key is one of
    :data:`_DOTTED_LIBRARY_KEYS` without quotes, quotes just the key.
    The value text and every other byte -- comments, ordering, blank
    lines -- are left untouched, and the file is written back only when
    something changed. Best effort: an :class:`OSError` is swallowed.
    """
    target = Path(path) if path is not None else Path(_settings.default_path)
    try:
        raw = target.read_bytes()
    except OSError:
        return
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    lines = []
    changed = False
    for line in text.splitlines(keepends=True):
        match = _BARE_DOTTED_LIBRARY_KEY.match(line)
        if match is None:
            lines.append(line)
            continue
        lines.append(
            f'{match.group(1)}"{match.group(2)}"{match.group(3)}{line[match.end() :]}'
        )
        changed = True
    if not changed:
        return
    try:
        target.write_text("".join(lines), encoding="utf-8", newline="")
    except OSError:
        return


#: Module-level aliases, so every existing call site reads the same as it
#: did before: ``config.load_channel(path)``.
load_channel = _settings.load_channel
load_last_port = _settings.load_port
load_last_recv_port = _settings.load_recv_port
load_device_id = _settings.load_device_id


def save_channel(channel: int, path: Optional[str] = None) -> None:
    """Remember the channel, keeping dotted library keys quoted scalars."""
    _requote_dotted_library_keys(path)
    _settings.save_channel(channel, path)
    _requote_dotted_library_keys(path)


def save_last_port(port: str, path: Optional[str] = None) -> None:
    """Remember the output port, keeping dotted library keys quoted."""
    _requote_dotted_library_keys(path)
    _settings.save_port(port, path)
    _requote_dotted_library_keys(path)


def save_last_recv_port(port: str, path: Optional[str] = None) -> None:
    """Remember the input port, keeping dotted library keys quoted."""
    _requote_dotted_library_keys(path)
    _settings.save_recv_port(port, path)
    _requote_dotted_library_keys(path)


def save_device_id(device_id: int, path: Optional[str] = None) -> None:
    """Remember the device id, keeping dotted library keys quoted."""
    _requote_dotted_library_keys(path)
    _settings.save_device_id(device_id, path)
    _requote_dotted_library_keys(path)


def save_ports(send_port: str, recv_port: str, path: Optional[str] = None) -> None:
    """Remember both ports at once, in one write.

    What the connection policy saves after a sweep: a half-written pair
    is a pair where the second half is lost. Dotted library keys are
    kept quoted scalars either side of the write.
    """
    _requote_dotted_library_keys(path)
    _settings.save_ports(send_port, recv_port, path)
    _requote_dotted_library_keys(path)


def load_port_pair(path: Optional[str] = None) -> Optional[Tuple[str, str]]:
    """The remembered port pair, or None.

    :meth:`vinsynlib.config.Settings.load_ports` answers only when *both*
    keys are present, because for most of the family a half-remembered pair
    is not a pair. Here it would also be wrong in the other direction: this
    tool has always written ``recv_port`` only when it differed from
    ``port``, so every config written before the remembered-port path existed
    would read as nothing remembered and the next launch would sweep every
    port again -- the exact thing the pair is for. One remembered output port
    is a complete pair unless the file says otherwise.
    """
    send = _settings.load_port(path)
    if not send:
        return None
    return (send, _settings.load_recv_port(path) or send)


def load_backup_root(path: Optional[str] = None) -> str:
    """The directory to look under for backups.

    ``backup_root`` is a path, and only a non-empty string is one: a
    hand-edited ``backup_root = 7`` falls back to
    :data:`DEFAULT_BACKUP_ROOT` rather than being joined onto as if it
    were a path.  The default is the bench's ``~/temp/sqr_backup``, so a
    settings file that has never heard of the key still finds the
    backups that are there.
    """
    data = _settings.read(path)[0]
    value = data.get("backup_root")
    if isinstance(value, str) and value.strip():
        return value
    return DEFAULT_BACKUP_ROOT


def _replace_top_level_array(text: str, key: str, parsed: str) -> Optional[str]:
    """Replace one top-level ``key = [...]`` with a TOML string holding it.

    ``parsed`` is the *value* the scalar must carry (the JSON list of
    categories); it is written with TOML escaping, so a quote inside a
    category cannot produce a file the parser would refuse. Only the
    value's own span is replaced: comments, unknown keys, table headers
    and every other line survive byte for byte, which is why this is a
    targeted edit rather than a whole-file rewrite.

    A missing, duplicated or unscannable assignment returns ``None`` so
    the caller can leave the file alone rather than guess at its shape.
    The search stops at the first table header: a nested ``categories``
    is not the top-level setting the caller loaded.
    """
    header = _first_table_header(text)
    top = text[:header] if header is not None else text
    pattern = re.compile(rf"(?m)^[ \t]*{re.escape(key)}[ \t]*=[ \t]*")
    matches = list(pattern.finditer(top))
    if len(matches) != 1:
        return None
    value_start = matches[0].end()
    if value_start >= len(text) or text[value_start] != "[":
        return None
    value_end = _array_end(text, value_start)
    if value_end is None:
        return None
    encoded = json.dumps(parsed)
    return text[:value_start] + encoded + text[value_end + 1 :]


def _string_end(text: str, start: int) -> Optional[int]:
    """The index just past the TOML string beginning at ``start``.

    Triple-quoted strings are read as one token, and a backslash escapes
    the next character inside a basic string, so a quote in a category
    name cannot be mistaken for the value's structure. ``None`` means the
    string never closes.
    """
    if text.startswith('"""', start) or text.startswith("'''", start):
        quote = text[start : start + 3]
    else:
        quote = text[start]
    i = start + len(quote)
    n = len(text)
    while i < n:
        if quote == '"' and text[i] == "\\":
            i += 2
            continue
        if text.startswith(quote, i):
            return i + len(quote)
        i += 1
    return None


def _first_table_header(text: str) -> Optional[int]:
    """The offset of the file's first table header, or ``None``.

    A header is a ``[`` (or ``[[``) as the first thing on its line, read
    outside strings, comments and open arrays -- so a bracket that opens
    a nested array on its own line inside a multi-line value, or one
    inside a quoted category, is not mistaken for a section. Stopping the
    top-level region at a *real* header is what keeps a nested
    ``categories`` out of the migration's reach; stopping at a bracket
    that is merely array content would hide a top-level assignment that
    comes after a multi-line value.
    """
    depth = 0
    at_line_start = True
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in ('"', "'"):
            end = _string_end(text, i)
            if end is None:
                return None
            i = end
            at_line_start = False
            continue
        if ch == "#":
            newline = text.find("\n", i)
            i = n if newline < 0 else newline + 1
            at_line_start = True
            continue
        if ch == "\n":
            at_line_start = True
            i += 1
            continue
        if ch in " \t\r":
            i += 1
            continue
        if ch == "[":
            if at_line_start and depth == 0:
                return i
            depth += 1
        elif ch == "]":
            depth -= 1
        at_line_start = False
        i += 1
    return None


def _array_end(text: str, start: int) -> Optional[int]:
    """The index of the ``]`` closing the array that opens at ``start``.

    Bracket depth is counted outside strings and comments, so a ``]``
    inside a category name cannot end the scan early. An unterminated
    string or array returns ``None``: a file this cannot read is not a
    file to rewrite.
    """
    depth = 0
    i = start
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in ('"', "'"):
            end = _string_end(text, i)
            if end is None:
                return None
            i = end
            continue
        if ch == "#":
            newline = text.find("\n", i)
            i = n if newline < 0 else newline + 1
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


def _migrate_legacy_categories(path: Optional[str], categories: list[Any]) -> None:
    """Rewrite a legacy TOML-list categories value as a scalar JSON string.

    The shared settings writer refuses files that hold lists, so a legacy
    file with ``categories = [...]`` would block every later update. This
    one-time migration replaces exactly the categories value -- nothing
    else in the file is rewritten, so comments, unknown scalar keys and
    table sections are preserved. A failure, or a value it cannot locate
    unambiguously, is silent: the in-memory load already returned the
    list, and a later save will retry through the normal path rather than
    dropping somebody's configuration.
    """
    import tomllib

    target = Path(path) if path is not None else Path(_settings.default_path)
    try:
        raw = target.read_bytes()
    except OSError:
        return
    # Decode exactly as the shared reader does: a file written by a build
    # using the locale codec may be CP1252, and a strict UTF-8 read here
    # would raise where ``Settings.read`` succeeded -- a legacy em dash in
    # the header would stop the program at startup. The write below is
    # UTF-8, so this pass repairs the encoding, as the shared writer does.
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    try:
        data = tomllib.loads(text)
    except Exception:
        return
    if not isinstance(data.get("categories"), list):
        return
    replaced = _replace_top_level_array(
        text, "categories", json.dumps(sorted(categories))
    )
    if replaced is None:
        return
    try:
        target.write_text(replaced, encoding="utf-8", newline="")
    except OSError:
        return


def load_ui_state(path: Optional[str] = None) -> Dict[str, Any]:  # noqa: C901
    """Load UI state: bank index, slot cursor, view mode, categories,
    rating filter, the remembered import folder, and the single-import
    opt-in choices."""
    data = _settings.read(path)[0]
    result: Dict[str, Any] = {}
    if "bank_index" in data and isinstance(data["bank_index"], int):
        result["bank_index"] = data["bank_index"]
    if "slot_cursor" in data and isinstance(data["slot_cursor"], int):
        result["slot_cursor"] = data["slot_cursor"]
    if "view_mode" in data and isinstance(data["view_mode"], str):
        result["view_mode"] = data["view_mode"]
    # Categories used to be written as a TOML list; the shared settings
    # writer refuses list-holding files, so they are now a scalar JSON
    # string. Accept both forms, returning a list either way, and ignore
    # anything that does not decode to a list. A legacy list is migrated
    # to the scalar form on read so later updates (e.g. toggles) can
    # persist through the settings writer's list guard.
    if "categories" in data:
        value = data["categories"]
        if isinstance(value, list):
            result["categories"] = list(value)
            _migrate_legacy_categories(path, value)
        elif isinstance(value, str):
            try:
                decoded = json.loads(value)
            except (ValueError, TypeError):
                decoded = None
            if isinstance(decoded, list):
                result["categories"] = list(decoded)
    # `isinstance(True, int)` is True, so the bool check comes first or
    # `rating_stars = true` loads as a one-star filter -- the same trap the
    # channel setting has, on the one key where it would look like a filter
    # rather than like a wrong MIDI channel.
    stars = data.get("rating_stars")
    if type(stars) is int and 0 <= stars <= 5:
        result["rating_stars"] = stars
        at_least = data.get("rating_at_least")
        result["rating_at_least"] = at_least is True
    # A TOML boolean is not an integer, and `isinstance(True, int)` is True:
    # check the bool before anything that could widen it, or a `1` in the
    # file would come back as a preference the user never set. `type(...) is
    # bool` is the narrowest check and the one the comment above the stars
    # key warns about.
    dismissed = data.get("scan_offer_dismissed")
    if type(dismissed) is bool:
        result["scan_offer_dismissed"] = dismissed
    # The import folder is a path, so only a string is accepted;
    # `import_folder = true` is a hand edit, not a folder, and is
    # ignored rather than joined onto as if it were a directory.
    import_folder = data.get("import_folder")
    if isinstance(import_folder, str):
        result["import_folder"] = import_folder
    # The single-import choices are booleans.  A hand-edited 1 is not the
    # same as a checkbox the user ticked, so reject anything that is not a
    # real bool rather than letting TOML's integer widen it.
    for key in (
        "import_store_permanently",
        "import_autoload_preview",
        "import_autoplay_preview",
        "library_autopreview",
        "library_autoplay",
    ):
        value = data.get(key)
        if type(value) is bool:
            result[key] = value
    return result


def save_ui_state(
    path: Optional[str] = None,
    *,
    bank_index: Any = UNSET,
    slot_cursor: Any = UNSET,
    view_mode: Any = UNSET,
    categories: Any = UNSET,
    rating_stars: Any = UNSET,
    rating_at_least: Any = UNSET,
    scan_offer_dismissed: Any = UNSET,
    import_folder: Any = UNSET,
    import_store_permanently: Any = UNSET,
    import_autoload_preview: Any = UNSET,
    import_autoplay_preview: Any = UNSET,
    library_autopreview: Any = UNSET,
    library_autoplay: Any = UNSET,
) -> None:
    """Save UI state (bank position, slot cursor, view mode, categories).

    Anything left at :data:`UNSET` is not passed on, so a caller that saves
    the view does not also rewrite the bank position. Passing ``None`` for a
    rating key is *not* the same thing: it removes it, which is what clearing
    a filter has to do -- the file otherwise keeps the old value and the
    filter comes back on the next launch.
    """
    changes: Dict[str, Any] = {}
    for key, value in (
        ("bank_index", bank_index),
        ("slot_cursor", slot_cursor),
        ("view_mode", view_mode),
        ("rating_stars", rating_stars),
        ("rating_at_least", rating_at_least),
        ("scan_offer_dismissed", scan_offer_dismissed),
        ("import_folder", import_folder),
        ("import_store_permanently", import_store_permanently),
        ("import_autoload_preview", import_autoload_preview),
        ("import_autoplay_preview", import_autoplay_preview),
        ("library_autopreview", library_autopreview),
        ("library_autoplay", library_autoplay),
    ):
        if value is not UNSET:
            changes[key] = value
    # Categories are multi-valued; the settings writer refuses lists, so
    # encode them as a scalar JSON string. None removes the key.
    if categories is not UNSET:
        if categories is None:
            changes["categories"] = None
        else:
            changes["categories"] = json.dumps(sorted(categories))
    if changes:
        # A legacy on-disk list blocks every update; migrate it first so
        # the scalar write below can succeed.
        on_disk = _settings.read(path)[0]
        legacy = on_disk.get("categories")
        if isinstance(legacy, list):
            _migrate_legacy_categories(path, legacy)
        # One key at a time through the public ui-state writer rather than
        # :meth:`Settings.update`, because this file is shared with the
        # library screen, whose keys are namespaced (``library.autoplay``).
        # ``update`` writes every key bare, and TOML reads a bare dotted
        # key as a table: the toggle then loads as nothing and the next
        # write is refused for holding tables. ``save_ui_state`` quotes a
        # dotted key, and spells removal as ``None`` -- the same meaning
        # the callers of this function already give a ``None`` value.
        #
        # ``Settings.save_ui_state(path=None)`` would pick the ui-state
        # default beside another file, so the settings path is named
        # explicitly: ``update(path=None)`` writes ``default_path``, and
        # that is what callers of this function expect.
        target = path if path is not None else _settings.default_path
        for key, value in changes.items():
            _settings.save_ui_state(key, value, target)
