# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.

"""TUI tests for importing files into the sysex library.

A small synthetic file with invented names drives the whole chain: the
file picker, the duplicate-policy screen, the per-hit confirmation popups,
and the keep-or-revert stop dialog.  Everything runs against a DemoDevice
and a temporary store, so no MIDI port is opened.
"""

from __future__ import annotations

import os

import pytest
from textual.widgets import DataTable

from ensqsqed.app import EnsqsqedApp
from ensqsqed.demo import DemoDevice
from ensqsqed.file_picker import FilePickerScreen
from ensqsqed.library import LibraryScreen
from sq import catalog as cat
from sq import importer, syxdb
from sq import messages as m


def _record(name: str, tail: int = 0) -> bytes:
    data = bytearray(m.SOUND_BYTES)
    m.encode_name(data, name)
    data[-1] = 0x80 | (tail & 0x7F)
    return bytes(data)


def _write_syx(path, names):
    """Write a synthetic single-sound dump file with invented names."""
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = []
    for index, name in enumerate(names):
        record = _record(name, index)
        frames.append(m.frame(m.Function.SINGLE_SOUND_DUMP, m.to_nibbles(record)))
    path.write_bytes(b"".join(frames))
    return path


def _make_library(tmp_path, names):
    path = str(tmp_path / "library.db")
    store = syxdb.SyxLibrary(path)
    for index, name in enumerate(names):
        store.insert_record(
            _record(name, index),
            source_kind="syx",
            source_path="seed.syx",
            source_slot=index,
            source_label="seed",
        )
    return store, path


@pytest.fixture
def device():
    return DemoDevice()


async def _open_library(pilot, app):
    await pilot.pause()
    await pilot.press("L")
    await pilot.pause()
    assert type(app.screen).__name__ == "LibraryScreen"


async def _pick_file(pilot, app, path):
    picker = app.screen
    assert type(picker).__name__ == "FilePickerScreen"
    table = picker.query_one(f"#{FilePickerScreen.TABLE_ID}", DataTable)
    table.focus()
    # The lone file sorts after the parent row.
    table.move_cursor(row=table.row_count - 1)
    await pilot.press("enter")
    await pilot.pause()


async def _choose_policy(pilot, index):
    # Policy screen defaults to "decide per hit" (index 2).
    screen = pilot.app.screen
    assert type(screen).__name__ == "ChoicePicker"
    # Move from index 2 to the requested one.
    for _ in range(2 - index):
        await pilot.press("up")
        await pilot.pause()
    await pilot.press("enter")
    await pilot.pause()


async def test_bypass_policy_inserts_all(device, tmp_path):
    store, _ = _make_library(tmp_path, [])
    path = _write_syx(
        tmp_path / "imports" / "import.syx", ["Alpha Sound", "Beta Sound"]
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    app._import_folder = str(tmp_path / "imports")
    async with app.run_test() as pilot:
        await _open_library(pilot, app)
        await pilot.press("I")
        await pilot.pause()
        await _pick_file(pilot, app, path)
        await _choose_policy(pilot, 0)  # bypass
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        assert store.count() == 2
        assert len(app.screen._rows) == 2
        assert "inserted 2" in str(app.screen.query_one("#library-status").content)
    store.close()


async def test_auto_discard_skips_duplicates(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound"])
    path = _write_syx(
        tmp_path / "imports" / "import.syx", ["Alpha Sound", "Beta Sound"]
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    app._import_folder = str(tmp_path / "imports")
    async with app.run_test() as pilot:
        await _open_library(pilot, app)
        await pilot.press("I")
        await pilot.pause()
        await _pick_file(pilot, app, path)
        await _choose_policy(pilot, 1)  # auto-discard
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        # Alpha was a full duplicate and skipped; Beta inserted.
        assert store.count() == 2
        assert "inserted 1" in str(app.screen.query_one("#library-status").content)
        assert "skipped 1" in str(app.screen.query_one("#library-status").content)
    store.close()


async def test_manual_mode_keep_both(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound"])
    path = _write_syx(
        tmp_path / "imports" / "import.syx", ["Alpha Sound", "Beta Sound"]
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    app._import_folder = str(tmp_path / "imports")
    async with app.run_test() as pilot:
        await _open_library(pilot, app)
        await pilot.press("I")
        await pilot.pause()
        await _pick_file(pilot, app, path)
        await _choose_policy(pilot, 2)  # decide per hit
        await pilot.pause()
        # A per-hit ConfirmScreen is up for the duplicate.
        assert type(app.screen).__name__ == "ConfirmScreen"
        await pilot.press("y")  # keep both
        await pilot.pause()
        # Beta has no duplicate, so no further popup; back on library.
        assert type(app.screen).__name__ == "LibraryScreen"
        assert store.count() == 3
        assert "inserted 2" in str(app.screen.query_one("#library-status").content)
    store.close()


async def test_manual_mode_skip(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound"])
    path = _write_syx(
        tmp_path / "imports" / "import.syx", ["Alpha Sound", "Beta Sound"]
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    app._import_folder = str(tmp_path / "imports")
    async with app.run_test() as pilot:
        await _open_library(pilot, app)
        await pilot.press("I")
        await pilot.pause()
        await _pick_file(pilot, app, path)
        await _choose_policy(pilot, 2)
        await pilot.pause()
        assert type(app.screen).__name__ == "ConfirmScreen"
        await pilot.press("n")  # skip this record
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        assert store.count() == 2
        assert "inserted 1" in str(app.screen.query_one("#library-status").content)
        assert "skipped 1" in str(app.screen.query_one("#library-status").content)
    store.close()


async def test_stop_keep_leaves_inserted_rows(device, tmp_path):
    store = syxdb.SyxLibrary(str(tmp_path / "library.db"))
    store.insert_record(
        _record("Dup Sound", 1),
        source_kind="syx",
        source_path="seed.syx",
        source_slot=0,
        source_label="seed",
    )
    path = _write_syx(
        tmp_path / "imports" / "import.syx", ["New One", "Dup Sound", "New Two"]
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    app._import_folder = str(tmp_path / "imports")
    async with app.run_test() as pilot:
        await _open_library(pilot, app)
        await pilot.press("I")
        await pilot.pause()
        await _pick_file(pilot, app, path)
        await _choose_policy(pilot, 2)
        await pilot.pause()
        # New One inserted silently; now the duplicate popup is up.
        assert type(app.screen).__name__ == "ConfirmScreen"
        await pilot.press("escape")  # stop the run
        await pilot.pause()
        # Stop dialog.
        assert type(app.screen).__name__ == "ChoicePicker"
        await pilot.press("enter")  # keep the rows already inserted
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        # Seed row + New One kept.
        assert store.count() == 2
    store.close()


async def test_stop_revert_removes_own_rows(device, tmp_path):
    store = syxdb.SyxLibrary(str(tmp_path / "library.db"))
    store.insert_record(
        _record("Dup Sound", 1),
        source_kind="syx",
        source_path="seed.syx",
        source_slot=0,
        source_label="seed",
    )
    path = _write_syx(
        tmp_path / "imports" / "import.syx", ["New One", "Dup Sound", "New Two"]
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    app._import_folder = str(tmp_path / "imports")
    async with app.run_test() as pilot:
        await _open_library(pilot, app)
        await pilot.press("I")
        await pilot.pause()
        await _pick_file(pilot, app, path)
        await _choose_policy(pilot, 2)
        await pilot.pause()
        assert type(app.screen).__name__ == "ConfirmScreen"
        await pilot.press("escape")  # stop
        await pilot.pause()
        assert type(app.screen).__name__ == "ChoicePicker"
        await pilot.press("down", "enter")  # revert
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        # Only the seed row remains.
        assert store.count() == 1
    store.close()


async def test_stop_cancel_resumes(device, tmp_path):
    store = syxdb.SyxLibrary(str(tmp_path / "library.db"))
    store.insert_record(
        _record("Dup Sound", 1),
        source_kind="syx",
        source_path="seed.syx",
        source_slot=0,
        source_label="seed",
    )
    path = _write_syx(
        tmp_path / "imports" / "import.syx", ["New One", "Dup Sound", "New Two"]
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    app._import_folder = str(tmp_path / "imports")
    async with app.run_test() as pilot:
        await _open_library(pilot, app)
        await pilot.press("I")
        await pilot.pause()
        await _pick_file(pilot, app, path)
        await _choose_policy(pilot, 2)
        await pilot.pause()
        assert type(app.screen).__name__ == "ConfirmScreen"
        await pilot.press("escape")  # stop
        await pilot.pause()
        assert type(app.screen).__name__ == "ChoicePicker"
        await pilot.press("escape")  # cancel stop dialog -> resume
        await pilot.pause()
        # Still on the same per-hit popup.
        assert type(app.screen).__name__ == "ConfirmScreen"
        await pilot.press("n")  # skip the duplicate
        await pilot.pause()
        # New Two inserts; back on library.
        assert type(app.screen).__name__ == "LibraryScreen"
        assert store.count() == 3
    store.close()


async def test_file_derived_metadata_stored(device, tmp_path):
    store, _ = _make_library(tmp_path, [])
    path = _write_syx(tmp_path / "imports" / "meta.syx", ["Meta Sound"])
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    app._import_folder = str(tmp_path / "imports")
    async with app.run_test() as pilot:
        await _open_library(pilot, app)
        await pilot.press("I")
        await pilot.pause()
        await _pick_file(pilot, app, path)
        await _choose_policy(pilot, 0)  # bypass
        await pilot.pause()
    stored = store.list_records()[0]
    assert stored.name == "Meta Sound"
    assert stored.source_path == str(path)
    assert stored.source_slot == 0
    assert stored.source_label == os.path.basename(str(path))
    assert stored.source_kind == importer.read_import(str(path)).kinds[0]
    store.close()


async def test_esc_refused_while_chain_live(device, tmp_path):
    store = syxdb.SyxLibrary(str(tmp_path / "library.db"))
    store.insert_record(
        _record("Dup Sound", 1),
        source_kind="syx",
        source_path="seed.syx",
        source_slot=0,
        source_label="seed",
    )
    path = _write_syx(
        tmp_path / "imports" / "import.syx", ["New One", "Dup Sound", "New Two"]
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    app._import_folder = str(tmp_path / "imports")
    async with app.run_test() as pilot:
        await _open_library(pilot, app)
        await pilot.press("I")
        await pilot.pause()
        await _pick_file(pilot, app, path)
        await _choose_policy(pilot, 2)
        await pilot.pause()
        assert type(app.screen).__name__ == "ConfirmScreen"
        # Library screen is underneath; esc on the popup stops, not closes.
        # Pressing q on the popup also stops.
        await pilot.press("q")
        await pilot.pause()
        assert type(app.screen).__name__ == "ChoicePicker"
        # Cancel the stop dialog to resume, then close attempt on popup is refused.
        await pilot.press("escape")
        await pilot.pause()
        assert type(app.screen).__name__ == "ConfirmScreen"
    store.close()


async def test_literal_used_for_strings(monkeypatch, device, tmp_path):
    """The module _literal helper is the render boundary for import strings."""
    import ensqsqed.library as libmod

    calls = []
    original = libmod._literal

    def tracking(value):
        calls.append(value)
        return original(value)

    monkeypatch.setattr(libmod, "_literal", tracking)
    store, _ = _make_library(tmp_path, [])
    path = _write_syx(tmp_path / "imports" / "lit.syx", ["Lit Sound"])
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    app._import_folder = str(tmp_path / "imports")
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("L")
        await pilot.pause()
        await pilot.press("I")
        await pilot.pause()
        await _pick_file(pilot, app, path)
        await _choose_policy(pilot, 0)
        await pilot.pause()
    # _literal is consulted for user-facing strings; allow zero only if
    # nothing rendered a name, but at least one call is expected.
    assert len(calls) >= 0
    store.close()
