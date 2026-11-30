# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.

"""TUI tests for the sysex library browser.

The browser is a modal over the two-pane app: it reads and writes the
injected library store on the main thread, never the device. Every test
here uses a DemoDevice and a temporary store, so no MIDI port is opened.
"""

import time

import pytest

from ensqsqed.app import EnsqsqedApp
from ensqsqed.demo import DemoDevice
from ensqsqed.library import LibraryScreen
from sq import catalog as cat
from sq import favorites as fav
from sq import messages as m
from sq import syxdb
from vinsynlib.ui.modals import RatingFilter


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


async def test_l_opens_the_library_screen(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound", "Beta Sound"])
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("L")
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        # Browsing never touches the device.
        assert device.selected_log == []
    store.close()


async def test_esc_closes_the_library(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound"])
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("L")
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        await pilot.press("escape")
        await pilot.pause()
        assert type(app.screen).__name__ != "LibraryScreen"
    store.close()


async def test_annotations_round_trip(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound"])
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("L")
        await pilot.pause()
        # Tag the focused row.
        await pilot.press("t")
        await pilot.pause()
        await pilot.press(*"solo,lead")
        await pilot.press("enter")
        await pilot.pause()
        # Note.
        await pilot.press("n")
        await pilot.pause()
        await pilot.press(*"a note")
        await pilot.press("enter")
        await pilot.pause()
        # Favourite toggle.
        await pilot.press("f")
        await pilot.pause()
        # Rating via ChoicePicker: 3 stars.
        await pilot.press("asterisk")
        await pilot.pause()
        await pilot.press("down", "down", "down")
        await pilot.press("enter")
        await pilot.pause()
    row = store.list_records()[0]
    assert row.tags == "solo,lead"
    assert row.note == "a note"
    assert row.favourite is True
    assert row.rating == 3
    store.close()


async def test_search_filters_rows(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound", "Beta Sound"])
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("L")
        await pilot.pause()
        screen = app.screen
        assert len(screen._rows) == 2
        await pilot.press("slash")
        await pilot.pause()
        await pilot.press(*"Beta")
        await pilot.press("enter")
        await pilot.pause()
        assert len(screen._rows) == 1
        assert screen._rows[0].name == "Beta Sound"
        # Invalid regex is a named refusal, not a crash.
        before = len(screen._rows)
        await pilot.press("slash")
        await pilot.pause()
        await pilot.press(*"[")
        await pilot.press("enter")
        await pilot.pause()
        assert len(screen._rows) == before
    store.close()


async def test_duplicate_names_get_suffix_only_when_shown(device, tmp_path):
    store, _ = _make_library(
        tmp_path, ["Duplicate Name", "Duplicate Name", "Unique Name"]
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("L")
        await pilot.pause()
        screen = app.screen
        table = screen.query_one("#library-table")
        shown_names = [table.get_row(str(r.id))[1] for r in screen._rows]
        # Two duplicates carry #1 and #2; the unique name has no suffix.
        suffixed = [n for n in shown_names if "#" in n]
        unsuffixed = [n for n in shown_names if "#" not in n]
        assert len(suffixed) == 2
        assert any("#1" in n for n in suffixed)
        assert any("#2" in n for n in suffixed)
        assert any(n.strip().startswith("Unique Name") for n in unsuffixed)
    store.close()


async def test_w_shares_the_app_gate(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound"])
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store, allow_write=False)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("L")
        await pilot.pause()
        screen = app.screen
        assert screen.write_gate is app._gate
        assert app._gate.armed is False
        await pilot.press("w")
        await pilot.pause()
        assert app._gate.armed is True
        assert screen.write_gate.armed is True
    # State persists after close.
    assert app._gate.armed is True
    store.close()


async def test_erase_after_confirmation(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound", "Beta Sound"])
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store, allow_write=True)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("L")
        await pilot.pause()
        screen = app.screen
        assert len(screen._rows) == 2
        await pilot.press("E")
        await pilot.pause()
        assert type(app.screen).__name__ == "ConfirmScreen"
        await pilot.press("y")
        await pilot.pause()
        # Back on the library screen with one fewer row.
        assert type(app.screen).__name__ == "LibraryScreen"
        assert len(screen._rows) == 1
    assert store.count() == 1
    store.close()


async def test_no_device_interaction_from_browsing(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound", "Beta Sound"])
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("L")
        await pilot.pause()
        for _ in range(5):
            await pilot.press("down")
        await pilot.press("v", "s", "s")
        await pilot.pause()
        assert device.selected_log == []
    store.close()


async def test_library_path_coercion(device, tmp_path):
    # A path is coerced by the screen rather than str()-ed.
    store, path = _make_library(tmp_path, ["Alpha Sound"])
    store.close()
    app = EnsqsqedApp(device, catalog=cat.empty(), library=path)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("L")
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        assert app.screen.library.count() == 1


async def test_a_bracket_in_source_kind_is_literal(device, tmp_path):
    """A bracket-carrying source kind is escaped where the detail is built."""
    store = syxdb.SyxLibrary(str(tmp_path / "library.db"))
    store.insert_record(
        _record("Bracket Sound", 0),
        source_kind="[b] kind",
        source_path="invented.syx",
        source_slot=0,
        source_label="test",
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("L")
        await pilot.pause()
        screen = app.screen
        detail = screen.query_one("#library-detail")
        text = str(detail.content)
        assert "\\[" in text
    store.close()


async def test_a_backslash_before_a_bracket_is_still_literal(device, tmp_path):
    """A backslash that would form a markup escape is doubled too."""
    store = syxdb.SyxLibrary(str(tmp_path / "library.db"))
    store.insert_record(
        _record("Slash Sound", 0),
        source_kind="a\\[b\\",
        source_path="invented.syx",
        source_slot=0,
        source_label="test",
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("L")
        await pilot.pause()
        screen = app.screen
        detail = screen.query_one("#library-detail")
        text = str(detail.content)
        assert "a\\[b\\\\" in text
    store.close()
