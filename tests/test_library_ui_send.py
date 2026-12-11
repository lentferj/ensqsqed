# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# ensqsqed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.

"""TUI tests for sending library sounds to the unit.

``i`` in the library browser turns the filtered selection into a frozen
``SourceBank`` and hands it to :class:`ensqsqed.syxdblib.EnsSender`, which
asks the edit-buffer-vs-permanent question and then reuses the app's own
send flow: the same gate, the same two confirmations, and the same
``send_sound_slots`` / ``store_sound_slots`` primitives the file import
uses.  Nothing here touches hardware; a DemoDevice holds the banks so
every write is observable.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from textual.widgets import Static

from ensqsqed.app import EnsqsqedApp
from ensqsqed.demo import DemoDevice
from ensqsqed.syxdbui import build_library_screen
from sq import catalog as cat
from sq import messages as m
from sq import syxdb

SOUNDS = 4


def _record(name: str, tail: int = 0) -> bytes:
    data = bytearray(m.SOUND_BYTES)
    m.encode_name(data, name)
    data[-1] = 0x80 | (tail & 0x7F)
    return bytes(data)


def _make_library(tmp_path, names):
    path = str(tmp_path / "library.db")
    store = syxdb.SyxLibrary(path)
    for index, name in enumerate(names):
        store.insert_record(
            _record(name, index),
            source_kind="syx",
            source_path="invented.syx",
            source_slot=index,
            source_label="test",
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


async def _until(pilot, ready, tries=300):
    for _ in range(tries):
        if ready():
            return
        await pilot.pause()
    raise AssertionError("the app never reached the state the test waited for")


async def _choose_mode(pilot, app, *, downs):
    await _until(pilot, lambda: type(app.screen).__name__ == "ChoicePicker")
    if downs:
        await pilot.press(*(["down"] * downs))
    await pilot.press("enter")
    await pilot.pause()


def _status(screen) -> str:
    return str(screen.query_one("#library-status").content)


def _is_refused(screen) -> bool:
    return screen.query_one("#library-status").has_class("refused")


async def test_send_lands_in_the_right_slots_with_readback(device, tmp_path):
    """A whole selection sends every filtered row and verifies by read-back."""
    names = [f"Tone {index:02d}" for index in range(SOUNDS)]
    store, _ = _make_library(tmp_path, names)
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store, allow_write=True)
    app._config_path = str(tmp_path / "config.toml")
    async with app.run_test() as pilot:
        screen = await _open(pilot, app)
        assert len(screen.current_rows()) == SOUNDS
        await pilot.press("i")
        await _choose_mode(pilot, app, downs=0)
        await _until(pilot, lambda: type(app.screen).__name__ == "ConfirmScreen")
        await pilot.press("y")
        await _until(pilot, lambda: type(app.screen).__name__ == "ConfirmScreen")
        await pilot.press("y")
        await _until(pilot, lambda: device.read_bank("INT")[0] == _record(names[0], 0))
        assert type(app.screen).__name__ == "LibraryScreen"

    bank = device.read_bank("INT")
    for index, name in enumerate(names):
        assert bank[index] == _record(name, index)
    store.close()


async def test_an_unarmed_gate_refuses_and_sends_nothing(device, tmp_path):
    """The gate is checked on the main thread; a refused send writes nothing."""
    names = [f"Tone {index:02d}" for index in range(SOUNDS)]
    store, _ = _make_library(tmp_path, names)
    before = dict(device.read_bank("INT"))
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store, allow_write=False)
    app._config_path = str(tmp_path / "config.toml")
    async with app.run_test() as pilot:
        screen = await _open(pilot, app)
        await pilot.press("i")
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        assert _is_refused(screen)
        status = _status(screen).lower()
        assert "write gate" in status or "locked" in status
    assert device.read_bank("INT") == before
    store.close()


async def test_real_names_reach_the_writer_without_suffix(device, tmp_path):
    """The stored record bytes -- real name included -- are what gets written."""
    # Two rows share a name, so the table would show a ``#n`` suffix, but
    # the bytes that reach the unit must still carry the real name.
    names = ["Shared Name", "Shared Name", "Other Name", "Fourth Name"]
    store, _ = _make_library(tmp_path, names)
    calls = []

    def send(group, writes):
        calls.append((group, {slot: bytes(raw) for slot, raw in writes.items()}))
        return SimpleNamespace(verified=True, diff_slots=())

    device.send_sound_slots = send
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store, allow_write=True)
    app._config_path = str(tmp_path / "config.toml")
    async with app.run_test() as pilot:
        await _open(pilot, app)
        await pilot.press("i")
        await _choose_mode(pilot, app, downs=0)
        await _until(pilot, lambda: type(app.screen).__name__ == "ConfirmScreen")
        await pilot.press("y")
        await _until(pilot, lambda: type(app.screen).__name__ == "ConfirmScreen")
        await pilot.press("y")
        await _until(pilot, lambda: len(calls) == 1)

    assert calls[0][0] == "INT"
    # Every record that reaches the writer is byte-identical to the stored
    # row, name field included -- no ``#n`` was ever written into it.
    rows = {row.source_slot: row for row in store.list_records()}
    for slot, raw in calls[0][1].items():
        assert raw == bytes(rows[slot].record)
    store.close()


async def test_filtered_rows_only_are_sent(device, tmp_path):
    """A search that narrows the view narrows the send plan too."""
    names = ["Alpha Sound", "Beta Sound", "Gamma Sound", "Delta Sound"]
    store, _ = _make_library(tmp_path, names)
    calls = []

    def send(group, writes):
        calls.append((group, dict(writes)))
        return SimpleNamespace(verified=True, diff_slots=())

    device.send_sound_slots = send
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store, allow_write=True)
    app._config_path = str(tmp_path / "config.toml")
    async with app.run_test() as pilot:
        screen = await _open(pilot, app)
        # Narrow to the single Beta row.
        await pilot.press("slash")
        await pilot.pause()
        await pilot.press(*"Beta")
        await pilot.press("enter")
        await pilot.pause()
        assert len(screen.current_rows()) == 1
        await pilot.press("i")
        await _choose_mode(pilot, app, downs=0)
        await _until(pilot, lambda: type(app.screen).__name__ == "ConfirmScreen")
        await pilot.press("y")
        await _until(pilot, lambda: type(app.screen).__name__ == "ConfirmScreen")
        await pilot.press("y")
        await _until(pilot, lambda: len(calls) == 1)

    assert len(calls[0][1]) == 1
    sent_slot = next(iter(calls[0][1]))
    assert sent_slot == 1  # Beta's stored source_slot
    store.close()


async def test_the_store_is_unchanged_after_a_send(device, tmp_path):
    """Sending writes the unit, not the library."""
    names = [f"Tone {index:02d}" for index in range(SOUNDS)]
    store, _ = _make_library(tmp_path, names)
    before_count = store.count()
    before_rows = [row.id for row in store.list_records(order="id")]
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store, allow_write=True)
    app._config_path = str(tmp_path / "config.toml")
    async with app.run_test() as pilot:
        await _open(pilot, app)
        await pilot.press("i")
        await _choose_mode(pilot, app, downs=0)
        await _until(pilot, lambda: type(app.screen).__name__ == "ConfirmScreen")
        await pilot.press("y")
        await _until(pilot, lambda: type(app.screen).__name__ == "ConfirmScreen")
        await pilot.press("y")
        await _until(pilot, lambda: device.read_bank("INT")[0] == _record(names[0], 0))

    assert store.count() == before_count
    assert [row.id for row in store.list_records(order="id")] == before_rows
    store.close()


async def test_permanent_store_choice_calls_store_primitive(device, tmp_path):
    """Choosing permanent passes store_permanently=True; edit buffer False."""
    names = [f"Tone {index:02d}" for index in range(SOUNDS)]
    store, _ = _make_library(tmp_path, names)
    sends = []
    stores = []

    def send(group, writes):
        sends.append((group, dict(writes)))
        return SimpleNamespace(verified=True, diff_slots=())

    def store_fn(group, writes):
        stores.append((group, dict(writes)))
        return SimpleNamespace(verified=True, diff_slots=())

    device.send_sound_slots = send
    device.store_sound_slots = store_fn
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store, allow_write=True)
    app._config_path = str(tmp_path / "config.toml")
    async with app.run_test() as pilot:
        await _open(pilot, app)
        # Default: edit buffer.
        await pilot.press("i")
        await _choose_mode(pilot, app, downs=0)
        await _until(pilot, lambda: type(app.screen).__name__ == "ConfirmScreen")
        await pilot.press("y")
        await _until(pilot, lambda: type(app.screen).__name__ == "ConfirmScreen")
        await pilot.press("y")
        await _until(pilot, lambda: len(sends) == 1)
        assert stores == []

        # Now choose permanent on a single row.
        await pilot.press("slash")
        await pilot.pause()
        await pilot.press(*"Tone 00")
        await pilot.press("enter")
        await pilot.pause()
        await pilot.press("i")
        await _choose_mode(pilot, app, downs=1)
        await _until(pilot, lambda: type(app.screen).__name__ == "ConfirmScreen")
        await pilot.press("y")
        await _until(pilot, lambda: type(app.screen).__name__ == "ConfirmScreen")
        await pilot.press("y")
        await _until(pilot, lambda: len(stores) == 1)
    store.close()


async def test_cancelling_mode_sends_nothing(device, tmp_path):
    """Cancelling the mode question sends nothing."""
    names = [f"Tone {index:02d}" for index in range(SOUNDS)]
    store, _ = _make_library(tmp_path, names)
    calls = []

    def send(group, writes):
        calls.append((group, dict(writes)))
        return SimpleNamespace(verified=True, diff_slots=())

    device.send_sound_slots = send
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store, allow_write=True)
    app._config_path = str(tmp_path / "config.toml")
    async with app.run_test() as pilot:
        await _open(pilot, app)
        await pilot.press("i")
        await _until(pilot, lambda: type(app.screen).__name__ == "ChoicePicker")
        await pilot.press("escape")
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
    assert calls == []
    store.close()


@pytest.mark.parametrize(("downs", "expected"), [(0, False), (1, True)])
async def test_ambiguous_source_slot_falls_back_to_single_import(
    device, tmp_path, downs, expected
):
    """A duplicate/missing source slot falls back to the single-mapping screen.

    The map opens with the mode just chosen, whatever the remembered file
    import setting is, and the remembered setting is not rewritten.
    """
    store = syxdb.SyxLibrary(str(tmp_path / "library.db"))
    store.insert_record(
        _record("A Sound", 0),
        source_kind="syx",
        source_path="invented.syx",
        source_slot=0,
        source_label="test",
    )
    store.insert_record(
        _record("B Sound", 1),
        source_kind="syx",
        source_path="invented.syx",
        source_slot=0,  # duplicate slot -> ambiguous
        source_label="test",
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store, allow_write=True)
    app._config_path = str(tmp_path / "config.toml")
    async with app.run_test() as pilot:
        await _open(pilot, app)
        await pilot.press("i")
        await _choose_mode(pilot, app, downs=downs)
        await _until(pilot, lambda: type(app.screen).__name__ == "SingleImportScreen")
        assert app.screen.store_permanently is expected
        assert app._import_store_permanently is False
    store.close()


async def test_a_bracket_in_a_failed_send_is_literal(device, tmp_path):
    """A failure's exception text is escaped on the app's status line."""
    names = [f"Tone {index:02d}" for index in range(SOUNDS)]
    store, _ = _make_library(tmp_path, names)
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store, allow_write=True)
    app._config_path = str(tmp_path / "config.toml")
    async with app.run_test() as pilot:
        await pilot.pause()
        app._import_done(
            "library",
            "INT",
            {},
            SimpleNamespace(path="invented.syx"),
            SimpleNamespace(verified=False, diff_slots=()),
            ValueError("[boom] wrote nothing"),
        )
        await pilot.pause()
        status = str(app.query_one("#status").content)
        assert status.startswith("import not sent: ")
        assert "\\[boom] wrote nothing" in status
    store.close()
