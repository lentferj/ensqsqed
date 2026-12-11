# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.

"""TUI tests for the shared sysex library browser.

The browser is :class:`vinsynlib.ui.library.LibraryScreen`, constructed by
:func:`ensqsqed.syxdbui.build_library_screen` and driven here through the
real app so the seams are the ones the ``L`` key hands over.  Every test
uses a DemoDevice and a temporary store, so no MIDI port is opened.
"""

from __future__ import annotations

import time

import pytest
from textual.widgets import DataTable, Static

from ensqsqed.app import EnsqsqedApp
from ensqsqed.demo import DemoDevice
from ensqsqed.syxdbui import build_library_screen
from sq import catalog as cat
from sq import favorites as fav
from sq import messages as m
from sq import syxdb
from vinsynlib.ui.library import markup_escape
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


async def _open(pilot, app, store):
    screen = build_library_screen(app)
    await app.push_screen(screen)
    await pilot.pause()
    return screen


async def test_shared_screen_opens_and_lists_rows(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound", "Beta Sound"])
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        screen = await _open(pilot, app, store)
        assert type(app.screen).__name__ == "LibraryScreen"
        assert len(screen.current_rows()) == 2
        # Browsing never touches the device.
        assert device.selected_log == []
    store.close()


async def test_escape_closes_the_library(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound"])
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        await _open(pilot, app, store)
        assert type(app.screen).__name__ == "LibraryScreen"
        await pilot.press("escape")
        await pilot.pause()
        assert type(app.screen).__name__ != "LibraryScreen"
    store.close()


async def test_annotations_round_trip(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound"])
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        await _open(pilot, app, store)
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
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        screen = await _open(pilot, app, store)
        assert len(screen.current_rows()) == 2
        await pilot.press("slash")
        await pilot.pause()
        await pilot.press(*"Beta")
        await pilot.press("enter")
        await pilot.pause()
        assert len(screen.current_rows()) == 1
        assert screen.current_rows()[0].name == "Beta Sound"
        # Invalid regex is a named refusal, not a crash.
        before = len(screen.current_rows())
        await pilot.press("slash")
        await pilot.pause()
        await pilot.press(*"[")
        await pilot.press("enter")
        await pilot.pause()
        assert len(screen.current_rows()) == before
    store.close()


async def test_duplicate_names_get_suffix_only_when_shown(device, tmp_path):
    store, _ = _make_library(
        tmp_path, ["Duplicate Name", "Duplicate Name", "Unique Name"]
    )
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        screen = await _open(pilot, app, store)
        table = screen.query_one("#library-table")
        shown_names = [table.get_row(str(r.id))[1] for r in screen.current_rows()]
        suffixed = [n for n in shown_names if "#" in n]
        unsuffixed = [n for n in shown_names if "#" not in n]
        assert len(suffixed) == 2
        assert any("#1" in n for n in suffixed)
        assert any("#2" in n for n in suffixed)
        assert any(n.strip().startswith("Unique Name") for n in unsuffixed)
    store.close()


async def test_w_shares_the_app_gate(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound"])
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        allow_write=False,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        screen = await _open(pilot, app, store)
        assert screen._write_gate is app._gate
        assert app._gate.armed is False
        await pilot.press("w")
        await pilot.pause()
        assert app._gate.armed is True
        assert screen._write_gate.armed is True
    assert app._gate.armed is True
    store.close()


async def test_erase_after_confirmation(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound", "Beta Sound"])
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        allow_write=True,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        screen = await _open(pilot, app, store)
        assert len(screen.current_rows()) == 2
        await pilot.press("E")
        await pilot.pause()
        assert type(app.screen).__name__ == "ConfirmScreen"
        await pilot.press("y")
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        assert len(screen.current_rows()) == 1
    assert store.count() == 1
    store.close()


async def test_no_device_interaction_from_browsing(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound", "Beta Sound"])
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        await _open(pilot, app, store)
        for _ in range(5):
            await pilot.press("down")
        await pilot.press("v", "s", "s")
        await pilot.pause()
        assert device.selected_log == []
    store.close()


async def test_library_path_coercion(device, tmp_path):
    store, path = _make_library(tmp_path, ["Alpha Sound"])
    store.close()
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=path,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        screen = build_library_screen(app)
        await app.push_screen(screen)
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        assert app.screen.library.count() == 1
    # close coerced store
    import contextlib

    with contextlib.suppress(Exception):
        app.screen.library.close()


async def test_a_bracket_in_source_kind_is_literal(device, tmp_path):
    store = syxdb.SyxLibrary(str(tmp_path / "library.db"))
    store.insert_record(
        _record("Bracket Sound", 0),
        source_kind="[b] kind",
        source_path="invented.syx",
        source_slot=0,
        source_label="test",
    )
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        screen = await _open(pilot, app, store)
        detail = screen.query_one("#library-detail")
        text = str(detail.content)
        assert "\\[" in text
    store.close()


async def test_a_backslash_before_a_bracket_is_still_literal(device, tmp_path):
    store = syxdb.SyxLibrary(str(tmp_path / "library.db"))
    store.insert_record(
        _record("Slash Sound", 0),
        source_kind="a\\[b\\",
        source_path="invented.syx",
        source_slot=0,
        source_label="test",
    )
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        screen = await _open(pilot, app, store)
        detail = screen.query_one("#library-detail")
        text = str(detail.content)
        # The detail line is markup, so the stored text must go through the
        # shared escaper exactly once. The escaper doubles backslashes that
        # precede a bracket on purpose, so the exact escape is what is
        # pinned here -- a bare value would let the bracket start a tag.
        assert markup_escape("a\\[b\\") in text
    store.close()


async def test_escape_backs_out_search_before_closing(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound", "Beta Sound"])
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        screen = await _open(pilot, app, store)
        await pilot.press("slash")
        await pilot.pause()
        await pilot.press(*"Beta")
        await pilot.press("enter")
        await pilot.pause()
        assert len(screen.current_rows()) == 1
        await pilot.press("escape")
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        assert len(screen.current_rows()) == 2
        await pilot.press("escape")
        await pilot.pause()
        assert type(app.screen).__name__ != "LibraryScreen"
    store.close()


async def test_v_cycles_three_views(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound", "Beta Sound"])
    # make one favourite
    store.set_favourite(store.list_records()[0].id, True)
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        screen = await _open(pilot, app, store)
        assert len(screen.current_rows()) == 2
        await pilot.press("v")
        await pilot.pause()
        assert len(screen.current_rows()) == 1
        await pilot.press("v")
        await pilot.pause()
        assert len(screen.current_rows()) == 1
        await pilot.press("v")
        await pilot.pause()
        assert len(screen.current_rows()) == 2
    store.close()


async def test_s_calls_cycle_sort(device, tmp_path):
    store, _ = _make_library(tmp_path, ["Alpha Sound", "Beta Sound"])
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        screen = await _open(pilot, app, store)
        await pilot.press("s")
        await pilot.pause()
        assert len(screen.current_rows()) == 2
    store.close()
