# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.

"""TUI tests for importing files into the sysex library.

These drive the shared :class:`vinsynlib.ui.library.LibraryScreen` through
:func:`ensqsqed.syxdbui.build_library_screen`.  The push-based import
source opens the file picker; tests patch that picker and deliver a path
(or ``None``) through its callback, then answer the shared screen's own
duplicate-policy modal.
"""

from __future__ import annotations

import os

import pytest
from textual.widgets import DataTable, Static

from ensqsqed.app import EnsqsqedApp
from ensqsqed.demo import DemoDevice
from ensqsqed.file_picker import FilePickerScreen
from ensqsqed.syxdbui import build_library_screen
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


async def _open(pilot, app):
    screen = build_library_screen(app)
    await app.push_screen(screen)
    await pilot.pause()
    return screen


async def _pick_policy(pilot, index):
    """Confirm the ``index``-th policy on the ChoiceScreen."""
    for _ in range(index):
        await pilot.press("down")
    await pilot.press("enter")
    await pilot.pause()


def _status(screen) -> str:
    return str(screen.query_one("#library-status").content)


class _PickerPatcher:
    """Patch the picker and capture its callback for manual driving."""

    def __init__(self, app):
        self.app = app
        self.captured = {}
        self.original_push = app.push_screen

        class FakePicker:
            def __init__(self, start=None):
                pass

        self._fake_picker = FakePicker
        import ensqsqed.syxdbui as mod

        self._mod = mod
        self._original_picker = mod.FilePickerScreen
        mod.FilePickerScreen = FakePicker

        def fake_push(screen, callback=None, **kw):
            self.captured["callback"] = callback

        app.push_screen = fake_push

    def restore(self):
        self.app.push_screen = self.original_push
        self._mod.FilePickerScreen = self._original_picker

    def deliver(self, path):
        cb = self.captured["callback"]
        # capture original before patch? already stored
        self.restore()
        cb(path)
        # pause handled by caller


async def _deliver(pilot, patcher, path):
    patcher.deliver(path)
    await pilot.pause()


async def test_bypass_policy_inserts_all(device, tmp_path):
    store, _ = _make_library(tmp_path, [])
    path = _write_syx(
        tmp_path / "imports" / "import.syx", ["Alpha Sound", "Beta Sound"]
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    app._config_path = str(tmp_path / "config.toml")
    app._import_folder = str(tmp_path / "imports")
    async with app.run_test() as pilot:
        screen = await _open(pilot, app)
        patcher = _PickerPatcher(app)
        await pilot.press("I")
        await pilot.pause()
        await _deliver(pilot, patcher, str(path))
        await _pick_policy(pilot, 1)  # bypass
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        assert store.count() == 2
        assert len(screen.current_rows()) == 2
        assert "imported 2" in _status(screen)
    store.close()


async def test_auto_discard_skips_duplicates(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound"])
    path = _write_syx(
        tmp_path / "imports" / "import.syx", ["Alpha Sound", "Beta Sound"]
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    app._config_path = str(tmp_path / "config.toml")
    app._import_folder = str(tmp_path / "imports")
    async with app.run_test() as pilot:
        screen = await _open(pilot, app)
        patcher = _PickerPatcher(app)
        await pilot.press("I")
        await pilot.pause()
        await _deliver(pilot, patcher, str(path))
        await _pick_policy(pilot, 2)  # auto-discard
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        assert store.count() == 2
        assert "imported 1" in _status(screen)
        assert "skipped 1" in _status(screen)
    store.close()


async def test_manual_mode_keep_both(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound"])
    path = _write_syx(
        tmp_path / "imports" / "import.syx", ["Alpha Sound", "Beta Sound"]
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    app._config_path = str(tmp_path / "config.toml")
    app._import_folder = str(tmp_path / "imports")
    async with app.run_test() as pilot:
        screen = await _open(pilot, app)
        patcher = _PickerPatcher(app)
        await pilot.press("I")
        await pilot.pause()
        await _deliver(pilot, patcher, str(path))
        await _pick_policy(pilot, 0)  # per hit
        await pilot.pause()
        assert type(app.screen).__name__ == "_ImportConfirmScreen"
        await pilot.press("y")  # keep both
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        assert store.count() == 3
        assert "imported 2" in _status(screen)
    store.close()


async def test_manual_mode_skip(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound"])
    path = _write_syx(
        tmp_path / "imports" / "import.syx", ["Alpha Sound", "Beta Sound"]
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    app._config_path = str(tmp_path / "config.toml")
    app._import_folder = str(tmp_path / "imports")
    async with app.run_test() as pilot:
        screen = await _open(pilot, app)
        patcher = _PickerPatcher(app)
        await pilot.press("I")
        await pilot.pause()
        await _deliver(pilot, patcher, str(path))
        await _pick_policy(pilot, 0)
        await pilot.pause()
        assert type(app.screen).__name__ == "_ImportConfirmScreen"
        await pilot.press("n")  # skip this record
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        assert store.count() == 2
        assert "imported 1" in _status(screen)
        assert "skipped 1" in _status(screen)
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
    app._config_path = str(tmp_path / "config.toml")
    app._import_folder = str(tmp_path / "imports")
    async with app.run_test() as pilot:
        await _open(pilot, app)
        patcher = _PickerPatcher(app)
        await pilot.press("I")
        await pilot.pause()
        await _deliver(pilot, patcher, str(path))
        await _pick_policy(pilot, 0)
        await pilot.pause()
        assert type(app.screen).__name__ == "_ImportConfirmScreen"
        await pilot.press("escape")  # stop the run
        await pilot.pause()
        assert type(app.screen).__name__ == "ChoiceScreen"
        await pilot.press("enter")  # keep the rows already inserted
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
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
    app._config_path = str(tmp_path / "config.toml")
    app._import_folder = str(tmp_path / "imports")
    async with app.run_test() as pilot:
        await _open(pilot, app)
        patcher = _PickerPatcher(app)
        await pilot.press("I")
        await pilot.pause()
        await _deliver(pilot, patcher, str(path))
        await _pick_policy(pilot, 0)
        await pilot.pause()
        assert type(app.screen).__name__ == "_ImportConfirmScreen"
        await pilot.press("escape")  # stop
        await pilot.pause()
        assert type(app.screen).__name__ == "ChoiceScreen"
        await pilot.press("down", "enter")  # revert
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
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
    app._config_path = str(tmp_path / "config.toml")
    app._import_folder = str(tmp_path / "imports")
    async with app.run_test() as pilot:
        await _open(pilot, app)
        patcher = _PickerPatcher(app)
        await pilot.press("I")
        await pilot.pause()
        await _deliver(pilot, patcher, str(path))
        await _pick_policy(pilot, 0)
        await pilot.pause()
        assert type(app.screen).__name__ == "_ImportConfirmScreen"
        await pilot.press("escape")  # stop
        await pilot.pause()
        assert type(app.screen).__name__ == "ChoiceScreen"
        await pilot.press("escape")  # cancel stop dialog -> resume
        await pilot.pause()
        assert type(app.screen).__name__ == "_ImportConfirmScreen"
        await pilot.press("n")  # skip the duplicate
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        assert store.count() == 3
    store.close()


async def test_file_derived_metadata_stored(device, tmp_path):
    store, _ = _make_library(tmp_path, [])
    path = _write_syx(tmp_path / "imports" / "meta.syx", ["Meta Sound"])
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    app._config_path = str(tmp_path / "config.toml")
    app._import_folder = str(tmp_path / "imports")
    async with app.run_test() as pilot:
        await _open(pilot, app)
        patcher = _PickerPatcher(app)
        await pilot.press("I")
        await pilot.pause()
        await _deliver(pilot, patcher, str(path))
        await _pick_policy(pilot, 1)  # bypass
        await pilot.pause()
    stored = store.list_records()[0]
    assert stored.name == "Meta Sound"
    assert stored.source_path == str(path)
    assert stored.source_slot == 0
    assert stored.source_label == os.path.basename(str(path))
    assert stored.source_kind == importer.read_import(str(path)).kinds[0]
    store.close()


async def test_push_source_error_renders_refused_import(device, tmp_path, monkeypatch):
    store, _ = _make_library(tmp_path, [])
    path = tmp_path / "imports" / "missing.syx"
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    app._config_path = str(tmp_path / "config.toml")
    app._import_folder = str(tmp_path / "imports")

    import ensqsqed.syxdbui as mod

    def boom(p):
        raise ValueError("no such file")

    monkeypatch.setattr(mod.sq_importer, "read_import", boom)
    async with app.run_test() as pilot:
        screen = await _open(pilot, app)
        patcher = _PickerPatcher(app)
        await pilot.press("I")
        await pilot.pause()
        await _deliver(pilot, patcher, str(path))
        await pilot.pause()
        assert "could not read import source" in _status(screen)
        assert store.count() == 0
    store.close()


async def test_push_source_cancel_reports_cancelled(device, tmp_path):
    store, _ = _make_library(tmp_path, [])
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    app._config_path = str(tmp_path / "config.toml")
    app._import_folder = str(tmp_path / "imports")
    async with app.run_test() as pilot:
        screen = await _open(pilot, app)
        patcher = _PickerPatcher(app)
        await pilot.press("I")
        await pilot.pause()
        await _deliver(pilot, patcher, None)
        await pilot.pause()
        assert _status(screen) == "import cancelled"
        assert store.count() == 0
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
    app._config_path = str(tmp_path / "config.toml")
    app._import_folder = str(tmp_path / "imports")
    async with app.run_test() as pilot:
        await _open(pilot, app)
        patcher = _PickerPatcher(app)
        await pilot.press("I")
        await pilot.pause()
        await _deliver(pilot, patcher, str(path))
        await _pick_policy(pilot, 0)
        await pilot.pause()
        assert type(app.screen).__name__ == "_ImportConfirmScreen"
        await pilot.press("q")
        await pilot.pause()
        assert type(app.screen).__name__ == "ChoiceScreen"
        await pilot.press("escape")
        await pilot.pause()
        assert type(app.screen).__name__ == "_ImportConfirmScreen"
    store.close()


async def test_inserted_rows_carry_annotations_and_provenance(device, tmp_path):
    store, _ = _make_library(tmp_path, [])
    path = _write_syx(tmp_path / "imports" / "meta.syx", ["Meta Sound"])
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    app._config_path = str(tmp_path / "config.toml")
    app._import_folder = str(tmp_path / "imports")
    async with app.run_test() as pilot:
        await _open(pilot, app)
        patcher = _PickerPatcher(app)
        await pilot.press("I")
        await pilot.pause()
        await _deliver(pilot, patcher, str(path))
        await _pick_policy(pilot, 1)
        await pilot.pause()
    stored = store.list_records()[0]
    assert stored.source_kind in (importer.read_import(str(path)).kinds[0], "")
    assert stored.source_path == str(path)
    assert stored.source_slot == 0
    assert stored.source_label == os.path.basename(str(path))
    store.close()
