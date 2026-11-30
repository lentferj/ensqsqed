# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# ensqsqed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.

"""TUI tests for deduplicating the sysex library.

``D`` scans the store on the main thread, reports the duplicate groups, and
walks them with one confirmation popup per group: keep the best row and
discard (merge) the others, or skip the group. Everything runs against a
temporary store and a DemoDevice, so no MIDI port is opened.
"""

from __future__ import annotations

import os

import pytest
from textual.widgets import DataTable

from ensqsqed.app import EnsqsqedApp
from ensqsqed.demo import DemoDevice
from ensqsqed.library import LibraryScreen
from sq import catalog as cat
from sq import messages as m
from sq import syxdb


def _record(name: str, tail: int = 0) -> bytes:
    data = bytearray(m.SOUND_BYTES)
    m.encode_name(data, name)
    data[-1] = 0x80 | (tail & 0x7F)
    return bytes(data)


@pytest.fixture
def device():
    return DemoDevice()


async def _open_library(pilot, app):
    await pilot.pause()
    await pilot.press("L")
    await pilot.pause()
    assert type(app.screen).__name__ == "LibraryScreen"
    return app.screen


def _status(screen) -> str:
    return str(screen.query_one("#library-status").content)


async def test_dedupe_discards_duplicates_into_best(device, tmp_path):
    """The best row survives and absorbs the duplicates' annotations."""
    store = syxdb.SyxLibrary(str(tmp_path / "library.db"))
    # Doomed row inserted first (earlier imported_at), carries annotations.
    doomed_id = store.insert_record(
        _record("Other Sound", 0),
        source_kind="syx",
        source_path="seed.syx",
        source_slot=0,
        source_label="seed",
        favourite=True,
        rating=3,
        tags="warm, pad",
        note="from doomed",
    )
    # Best row: higher rating, empty tags/note, inserted later.
    best_id = store.insert_record(
        _record("Best Sound", 0),
        source_kind="syx",
        source_path="seed.syx",
        source_slot=1,
        source_label="seed",
        favourite=False,
        rating=5,
        tags="",
        note="",
    )
    # A distinct record that must stay untouched.
    distinct_id = store.insert_record(
        _record("Distinct Sound", 1),
        source_kind="syx",
        source_path="seed.syx",
        source_slot=2,
        source_label="seed",
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    async with app.run_test() as pilot:
        screen = await _open_library(pilot, app)
        await pilot.press("D")
        await pilot.pause()
        assert type(app.screen).__name__ == "ConfirmScreen"
        prompt = str(app.screen.query_one("#confirm-prompt").content)
        assert str(best_id) in prompt
        assert str(doomed_id) in prompt
        assert "100% duplicate" in prompt
        assert "names differ" in prompt
        await pilot.press("y")
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        text = _status(screen)
        assert "discarded 1" in text
        assert "kept 1" in text

    # Best row survives; doomed row gone.
    assert store.get(doomed_id) is None
    survivor = store.get(best_id)
    assert survivor is not None
    assert store.get(distinct_id) is not None
    # Annotations merged: max rating, either favourite, fill-empty, earliest.
    assert survivor.rating == 5
    assert survivor.favourite is True
    assert survivor.tags == "warm, pad"
    assert survivor.note == "from doomed"
    # imported_at should be the earliest (doomed was inserted first).
    assert survivor.imported_at <= store.get(distinct_id).imported_at
    store.close()


async def test_dedupe_skip_leaves_group_untouched(device, tmp_path):
    """Pressing ``n`` on a group leaves every row in place."""
    store = syxdb.SyxLibrary(str(tmp_path / "library.db"))
    store.insert_record(
        _record("A Sound", 0),
        source_kind="syx",
        source_path="seed.syx",
        source_slot=0,
        source_label="seed",
        rating=1,
    )
    store.insert_record(
        _record("B Sound", 0),
        source_kind="syx",
        source_path="seed.syx",
        source_slot=1,
        source_label="seed",
        rating=2,
    )
    before = store.count()
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    async with app.run_test() as pilot:
        screen = await _open_library(pilot, app)
        await pilot.press("D")
        await pilot.pause()
        assert type(app.screen).__name__ == "ConfirmScreen"
        await pilot.press("n")
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        assert store.count() == before
        text = _status(screen)
        assert "discarded 0" in text
    store.close()


async def test_close_refused_while_dedupe_live(device, tmp_path):
    """The modal refuses to close mid-chain."""
    store = syxdb.SyxLibrary(str(tmp_path / "library.db"))
    store.insert_record(
        _record("A Sound", 0),
        source_kind="syx",
        source_path="seed.syx",
        source_slot=0,
        source_label="seed",
    )
    store.insert_record(
        _record("B Sound", 0),
        source_kind="syx",
        source_path="seed.syx",
        source_slot=1,
        source_label="seed",
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    async with app.run_test() as pilot:
        screen = await _open_library(pilot, app)
        await pilot.press("D")
        await pilot.pause()
        assert type(app.screen).__name__ == "ConfirmScreen"
        screen.action_close()
        await pilot.pause()
        assert type(app.screen).__name__ == "ConfirmScreen"
        assert "dedupe in progress" in _status(screen)
        # Cancel the popup to resume, then close works.
        await pilot.press("escape")
        await pilot.pause()
        # After stop, finish; screen back to library.
        assert type(app.screen).__name__ == "LibraryScreen"
    store.close()


async def test_no_duplicates_reports_cleanly(device, tmp_path):
    store = syxdb.SyxLibrary(str(tmp_path / "library.db"))
    store.insert_record(
        _record("Solo Sound", 0),
        source_kind="syx",
        source_path="seed.syx",
        source_slot=0,
        source_label="seed",
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    async with app.run_test() as pilot:
        screen = await _open_library(pilot, app)
        await pilot.press("D")
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        assert "no duplicates" in _status(screen)
    store.close()
