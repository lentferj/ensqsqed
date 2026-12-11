# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# ensqsqed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.

"""The sysex library browser: the shared screen, constructed for this app.

The browser itself is :class:`vinsynlib.ui.library.LibraryScreen`; what is
left here is the construction the app's ``L`` key asks for. Every
project-specific piece arrives at the shared screen as a constructor seam:
the store, the favourites surface, the write gate, the device adapters of
:mod:`ensqsqed.syxdblib`, and the two ui-state toggles' file. The screen
is pushed by the app and dismissed by itself, so the dependency still runs
one way only.

The ui-state toggles live in the app's own ui-state file: the screen is
handed the app's ui-state path and the app's own
:class:`~vinsynlib.config.Settings` object, so the toggles it persists
carry this app's owner stamp and the screen's ``library.*`` keys sit
beside the app's other remembered keys in one file with one owner.
:func:`_migrate_ui_toggles` seeds those keys once from the old
``library_autopreview`` / ``library_autoplay`` keys, which stay in the
file untouched.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from ensqsqed.file_picker import FilePickerScreen
from ensqsqed.syxdblib import EnsCaptureSource, EnsPreviewer, EnsSender
from sq import config as sq_config
from sq import importer as sq_importer
from sq import syxdb as sq_syxdb
from vinsynlib.ui.library import LibraryScreen as _SharedLibraryScreen
from vinsynlib.ui.library import SourceRow

__all__ = ["LibraryScreen", "build_library_screen"]

# Re-export the shared screen under its own name.
LibraryScreen = _SharedLibraryScreen

#: The old key names this app's browser persisted its preview toggles
#: under. They are read once for the migration and never written again.
_LEGACY_TOGGLE_KEYS: tuple[tuple[str, str], ...] = (
    ("library_autopreview", "library.autopreview"),
    ("library_autoplay", "library.autoplay"),
)


def _migrate_ui_toggles(app_ui_state_path: Any) -> bool:
    """Seed the shared screen's toggles from the old keys, once.

    The old build persisted its preview toggles under the ``library_*``
    names in this same file, which the screen now writes under the new
    dotted keys. If the new key is absent and the old one is present,
    the value is written under the new key. The old keys are never
    removed -- other tools may still read them -- and a second run is a
    no-op, because the new key is present.
    """
    if app_ui_state_path is None:
        return False
    settings = sq_config.settings()
    migrated = False
    for old_key, new_key in _LEGACY_TOGGLE_KEYS:
        if settings.load_ui_bool(new_key, app_ui_state_path) is not None:
            continue
        old = settings.load_ui_bool(old_key, app_ui_state_path)
        if old is not None:
            settings.save_ui_state(new_key, old, app_ui_state_path)
            migrated = True
    return migrated


def _autoplay_reader(app_ui_state_path: Any) -> Callable[[], bool]:
    """The previewer's view of the screen's auto-play toggle."""

    def autoplay() -> bool:
        if app_ui_state_path is None:
            return False
        value = sq_config.settings().load_ui_bool("library.autoplay", app_ui_state_path)
        return value is True

    return autoplay


def _row_note(record: Any, match: Any = None) -> str:
    """The record's digest prefixes."""
    # Resolve digests whether the record is a store row or raw bytes.
    sound_digest: str | None = None
    full_digest: str | None = None
    if hasattr(record, "sound_digest") and hasattr(record, "full_digest"):
        sound_digest = str(record.sound_digest)
        full_digest = str(record.full_digest)
    else:
        try:
            sound_digest = sq_syxdb.sound_digest(bytes(record))
            full_digest = sq_syxdb.full_digest(bytes(record))
        except Exception:
            sound_digest = None
            full_digest = None
    if sound_digest is None or full_digest is None:
        return ""
    return f"sound {sound_digest[:16]} · full {full_digest[:16]}"


def _source_label(source: Any) -> str:
    label = getattr(source, "label", None)
    if label:
        return str(label)
    path = getattr(source, "path", "") or ""
    return os.path.basename(path)


def _import_source(app: Any) -> Callable[[], None]:  # noqa: C901
    """Push-based import source: opens the file picker, delivers via stage_import."""

    def source() -> None:  # noqa: C901
        start = getattr(app, "_import_folder", None)
        if not start:
            try:
                start = sq_config.load_ui_state(app._config_path).get("import_folder")
            except Exception:
                start = None

        picker = FilePickerScreen(start=start or "")

        def picked(path: str | None) -> None:  # noqa: C901
            # Persist the picker's folder, as the old screen did.
            try:
                folder = str(picker.folder)
            except Exception:
                folder = None
            if folder:
                if hasattr(app, "_import_folder"):
                    app._import_folder = folder
                try:
                    sq_config.save_ui_state(path=app._config_path, import_folder=folder)
                except Exception:  # noqa: S110
                    pass
            screen = getattr(app, "screen", None)
            stage = getattr(screen, "stage_import", None)
            if not path:
                if callable(stage):
                    stage()
                return
            try:
                imported = sq_importer.read_import(path)
            except (OSError, ValueError) as exc:
                if callable(stage):
                    stage(error=f"{path}: {exc}")
                return
            rows: list[SourceRow] = []
            for sound in getattr(imported, "sounds", []) or []:
                annotation = getattr(sound, "annotation", None)
                rows.append(
                    SourceRow(
                        name=sound.name,
                        record=sound.raw,
                        kind="sound",
                        slot=sound.index,
                        source_kind=(
                            imported.kinds[0]
                            if getattr(imported, "kinds", None)
                            else ""
                        ),
                        source_path=getattr(imported, "path", "") or "",
                        source_label=_source_label(imported),
                        favourite=(
                            False
                            if annotation is None
                            else bool(getattr(annotation, "favourite", False))
                        ),
                        rating=0
                        if annotation is None
                        else getattr(annotation, "rating", 0),
                        tags=""
                        if annotation is None
                        else getattr(annotation, "tags", ""),
                        note=""
                        if annotation is None
                        else getattr(annotation, "note", ""),
                    )
                )
            if callable(stage):
                stage(rows)

        app.push_screen(picker, picked)

    return source


def _coerce_library(value: Any) -> Any:
    """Coerce ``value`` into a store for the shared screen.

    A store -- anything with callable ``list_records`` -- passes through
    unchanged. A path, a ``str`` or an ``os.PathLike``, is opened
    through this app's :class:`~sq.syxdb.SyxLibrary`, which binds this
    app's codec so later inserts and captures through the store work;
    the shared screen's own path coercion would open one without a
    codec. ``None`` yields the app's default store. Anything else is
    returned unchanged, and the shared screen reports its own wiring
    error, so no arbitrary object is ``str()``-ed into a file name.
    """
    if value is None:
        return sq_syxdb.SyxLibrary()
    if callable(getattr(value, "list_records", None)):
        return value
    if isinstance(value, (str, os.PathLike)):
        return sq_syxdb.SyxLibrary(os.fspath(value))
    return value


def build_library_screen(app: Any) -> LibraryScreen:
    """Construct the shared library screen with this app's seams."""
    _migrate_ui_toggles(getattr(app, "_config_path", None))

    library = _coerce_library(getattr(app, "library", None))

    capture_source = EnsCaptureSource(
        getattr(app, "device", None),
        exchange=getattr(app, "_exchange", None),
        busy_gate=getattr(app, "_busy_gate", None),
        is_busy=lambda: getattr(app, "_busy", False),
        favorites=getattr(app, "favorites", None),
    )

    previewer = EnsPreviewer(
        getattr(app, "device", None),
        exchange=getattr(app, "_exchange", None),
        busy_gate=getattr(app, "_busy_gate", None),
        write_gate=getattr(app, "_gate", None),
        is_busy=lambda: getattr(app, "_busy", False),
        autoplay=_autoplay_reader(getattr(app, "_config_path", None)),
    )

    sender = EnsSender(app)

    def import_source() -> None:
        _import_source(app)()

    screen = _SharedLibraryScreen(
        library,
        favorites=getattr(app, "favorites", None),
        write_gate=getattr(app, "_gate", None),
        capture_source=capture_source,
        send_handler=sender.send,
        previewer=previewer,
        import_source=import_source,
        ui_state_path=getattr(app, "_config_path", None),
        ui_state_settings=sq_config.settings(),
        row_note=_row_note,
    )
    return screen
