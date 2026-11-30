# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# TUI tests for sending library sounds to the unit.
#
# ``i`` in the library browser turns the filtered selection into a send plan
# for the existing write path: the same gate, the same two confirmations, and
# the same ``send_sound_slots`` / ``store_sound_slots`` primitives the file
# import uses.  Nothing here touches hardware; a DemoDevice holds the banks so
# every write is observable.

from __future__ import annotations

from types import SimpleNamespace
from typing import Callable

import pytest
from textual.widgets import Checkbox

from ensqsqed.app import EnsqsqedApp
from ensqsqed.demo import DemoDevice
from ensqsqed.library import LibraryScreen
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


async def _open_library(pilot, app):
    await pilot.pause()
    await pilot.press("L")
    await pilot.pause()
    assert type(app.screen).__name__ == "LibraryScreen"
    return app.screen


async def _wait_until(pilot, predicate, tries=300):
    for _ in range(tries):
        await pilot.pause()
        if predicate():
            return True
    return False


def _status(screen) -> str:
    return str(screen.query_one("#library-status").content)


def _is_refused(screen) -> bool:
    return screen.query_one("#library-status").has_class("refused")


async def test_send_lands_in_the_right_slots_with_readback(device, tmp_path):
    """A whole selection sends every filtered row and verifies by read-back."""
    names = [f"Tone {index:02d}" for index in range(SOUNDS)]
    store, _ = _make_library(tmp_path, names)
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store, allow_write=True)
    async with app.run_test() as pilot:
        screen = await _open_library(pilot, app)
        assert len(screen._rows) == SOUNDS
        await pilot.press("i")
        await pilot.pause()
        assert type(app.screen).__name__ == "ConfirmScreen"
        await pilot.press("y")
        await pilot.pause()
        assert type(app.screen).__name__ == "ConfirmScreen"
        await pilot.press("y")
        await pilot.pause()
        assert await _wait_until(
            pilot, lambda: device.read_bank("INT")[0] == _record(names[0], 0)
        )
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
    async with app.run_test() as pilot:
        screen = await _open_library(pilot, app)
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
    async with app.run_test() as pilot:
        await _open_library(pilot, app)
        await pilot.press("i")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        assert await _wait_until(pilot, lambda: len(calls) == 1)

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
    async with app.run_test() as pilot:
        screen = await _open_library(pilot, app)
        # Narrow to the single Beta row.
        await pilot.press("slash")
        await pilot.pause()
        await pilot.press(*"Beta")
        await pilot.press("enter")
        await pilot.pause()
        assert len(screen._rows) == 1
        await pilot.press("i")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        assert await _wait_until(pilot, lambda: len(calls) == 1)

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
    async with app.run_test() as pilot:
        await _open_library(pilot, app)
        await pilot.press("i")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        assert await _wait_until(
            pilot, lambda: device.read_bank("INT")[0] == _record(names[0], 0)
        )

    assert store.count() == before_count
    assert [row.id for row in store.list_records(order="id")] == before_rows
    store.close()


async def test_permanent_store_defaults_off_and_calls_store_primitive(device, tmp_path):
    """The checkbox defaults to off; checking it switches to the store primitive."""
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
    async with app.run_test() as pilot:
        screen = await _open_library(pilot, app)
        # Default: unchecked.
        assert screen.store_permanently is False
        await pilot.press("i")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        assert await _wait_until(pilot, lambda: len(sends) == 1)
        assert stores == []

        # Now check the box and send again (one row via search to keep it small).
        await pilot.press("slash")
        await pilot.pause()
        await pilot.press(*"Tone 00")
        await pilot.press("enter")
        await pilot.pause()
        checkbox = screen.query_one("#store-permanently", Checkbox)
        checkbox.value = True
        await pilot.pause()
        assert screen.store_permanently is True
        await pilot.press("i")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        assert await _wait_until(pilot, lambda: len(stores) == 1)
    store.close()


async def test_a_bracket_in_a_failed_send_is_literal(device, tmp_path):
    """A failure's exception text is escaped on the app's status line."""
    names = [f"Tone {index:02d}" for index in range(SOUNDS)]
    store, _ = _make_library(tmp_path, names)
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store, allow_write=True)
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
