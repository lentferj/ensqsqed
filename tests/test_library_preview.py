# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.

"""Pilot-driven tests for the shared library preview behaviour.

A preview is an edit-buffer load: it sends one stored record into the
unit's Edit Sound buffer, reads it back to verify, and optionally
auditions it.  It never writes the library store.  These tests drive
:class:`vinsynlib.ui.library.LibraryScreen` through the real app.
"""

from __future__ import annotations

import contextlib
from typing import Callable

import pytest
from textual.widgets import DataTable, Static

from ensqsqed.app import EnsqsqedApp
from ensqsqed.demo import DemoDevice
from ensqsqed.syxdbui import build_library_screen
from sq import catalog as cat
from sq import config as cfg
from sq import favorites as fav
from sq import messages as m
from sq import syxdb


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


async def _wait_until(pilot, predicate: Callable[[], bool], tries: int = 200):
    for _ in range(tries):
        await pilot.pause(delay=0.05)
        if predicate():
            return True
    return False


def _status(screen) -> str:
    return str(screen.query_one("#library-status").content)


def _is_refused(screen) -> bool:
    return screen.query_one("#library-status").has_class("refused")


NAMES = ["Alpha Sound", "Beta Sound", "Gamma Sound"]


async def test_preview_sends_edit_buffer_dump_and_stores_nothing(device, tmp_path):
    store, _ = _make_library(tmp_path, NAMES)
    sends: list = []
    stores: list = []
    device.send_sound_slots = lambda group, writes: sends.append((group, dict(writes)))
    device.store_sound_slots = lambda group, writes: stores.append(
        (group, dict(writes))
    )
    before_count = store.count()
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        allow_write=True,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        screen = await _open(pilot, app, store)
        focused = screen._cursor_record()
        assert focused is not None
        await pilot.press("l")
        await pilot.pause()
        assert device.send_sound_current_log[-1] == bytes(focused.record)
        assert sends == []
        assert stores == []
    assert store.count() == before_count
    store.close()


async def test_preview_verified_and_mismatch_reports(device, tmp_path):
    store, _ = _make_library(tmp_path, NAMES)
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        allow_write=True,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        screen = await _open(pilot, app, store)
        focused = screen._cursor_record()
        assert focused is not None
        before_log = len(device.send_sound_current_log)
        await pilot.press("l")
        await pilot.pause()
        assert (
            "preview: loaded and verified" in _status(screen).lower()
            or "verified" in _status(screen).lower()
        )
        assert len(device.send_sound_current_log) == before_log + 1
        assert not _is_refused(screen)

        raw = bytes(focused.record)
        altered = bytearray(raw)
        altered[10] ^= 0xFF
        altered_bytes = bytes(altered)

        def read_altered(timeout=None):
            return altered_bytes

        device.read_current_sound = read_altered
        before_log = len(device.send_sound_current_log)
        await pilot.press("l")
        await pilot.pause()
        status = _status(screen).lower()
        assert "preview mismatch" in status
        assert "preview verified" not in status
        assert "10" in status
        assert _is_refused(screen)
    store.close()


async def test_audition_only_when_auto_play_on(device, tmp_path):
    store, _ = _make_library(tmp_path, NAMES)
    ui_path = tmp_path / "ui.toml"
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        allow_write=True,
        config_path=str(ui_path),
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        screen = await _open(pilot, app, store)
        before_audition = len(device.audition_log)
        await pilot.press("l")
        await pilot.pause()
        assert len(device.audition_log) == before_audition

        await pilot.press("p")
        await pilot.pause()
        assert "auto-play on" in _status(screen).lower()
        await pilot.press("l")
        await pilot.pause()
        assert len(device.audition_log) == before_audition + 1
        assert "preview: loaded and verified" in _status(screen).lower()
    store.close()


async def test_preview_refused_when_gate_unarmed(device, tmp_path):
    store, _ = _make_library(tmp_path, NAMES)
    before_log = len(device.send_sound_current_log)
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        allow_write=False,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        screen = await _open(pilot, app, store)
        await pilot.press("l")
        await pilot.pause()
        assert _is_refused(screen)
        status = _status(screen).lower()
        assert "write gate" in status or "locked" in status
        assert len(device.send_sound_current_log) == before_log
    store.close()


async def test_preview_refused_when_gate_missing(device, tmp_path):
    store, _ = _make_library(tmp_path, NAMES)
    before_log = len(device.send_sound_current_log)
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        allow_write=True,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    app._write_gate = None
    async with app.run_test() as pilot:
        screen = await _open(pilot, app, store)
        await pilot.press("l")
        await pilot.pause()
        assert _is_refused(screen)
        assert len(device.send_sound_current_log) == before_log
    store.close()


async def test_auto_preview_locked_gate_stays_quiet(device, tmp_path):
    store, _ = _make_library(tmp_path, NAMES)
    before_log = len(device.send_sound_current_log)
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        allow_write=False,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        screen = await _open(pilot, app, store)
        await pilot.press("a")
        await pilot.pause()
        toggle_status = _status(screen)
        assert "auto-preview on" in toggle_status.lower()
        await pilot.press("down")
        await pilot.pause()
        assert _status(screen) == toggle_status
        await pilot.press("down")
        await pilot.pause()
        assert _status(screen) == toggle_status
        await pilot.pause(delay=0.7)
        assert len(device.send_sound_current_log) == before_log
    store.close()


async def test_debounce_one_preview_after_burst(device, tmp_path):
    store, _ = _make_library(tmp_path, NAMES)
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        allow_write=True,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        screen = await _open(pilot, app, store)
        await pilot.press("a")
        await pilot.pause()
        before_log = len(device.send_sound_current_log)
        await pilot.press("down")
        await pilot.pause()
        await pilot.press("down")
        await pilot.pause()
        last_focused = screen._cursor_record()
        assert last_focused is not None
        await pilot.pause(delay=0.7)
        assert len(device.send_sound_current_log) == before_log + 1
        assert device.send_sound_current_log[-1] == bytes(last_focused.record)
    store.close()


async def test_cursor_movement_silent_when_auto_preview_off(device, tmp_path):
    store, _ = _make_library(tmp_path, NAMES)
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        allow_write=True,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        await _open(pilot, app, store)
        before_log = len(device.send_sound_current_log)
        for _ in range(4):
            await pilot.press("down")
            await pilot.pause()
        await pilot.pause(delay=0.7)
        assert len(device.send_sound_current_log) == before_log
    store.close()


async def test_dialog_during_debounce_cancels_pending_preview(device, tmp_path):
    store, _ = _make_library(tmp_path, NAMES)
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        allow_write=True,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        await _open(pilot, app, store)
        await pilot.press("a")
        await pilot.pause()
        before_log = len(device.send_sound_current_log)
        await pilot.press("down")
        await pilot.pause()
        from vinsynlib.ui.confirm import ConfirmScreen

        app.push_screen(ConfirmScreen("cancel pending preview"))
        await pilot.pause()
        await pilot.pause(delay=0.7)
        assert len(device.send_sound_current_log) == before_log
        with contextlib.suppress(Exception):
            app.pop_screen()
        await pilot.pause()
    store.close()


async def test_close_during_preview_drops_report(device, tmp_path):
    store, _ = _make_library(tmp_path, NAMES)
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        allow_write=True,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        screen = await _open(pilot, app, store)
        await pilot.press("l")
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()
        assert type(app.screen).__name__ != "LibraryScreen"
        await pilot.pause(delay=0.8)
        assert screen._preview_in_flight is False
    store.close()


async def test_preview_toggles_persist(device, tmp_path):
    store, _ = _make_library(tmp_path, NAMES)
    ui_path = tmp_path / "ui.toml"
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        config_path=str(ui_path),
        allow_write=True,
    )
    async with app.run_test() as pilot:
        await _open(pilot, app, store)
        await pilot.press("a")
        await pilot.pause()
        await pilot.press("p")
        await pilot.pause()
    settings = cfg.settings()
    assert settings.load_ui_bool("library.autopreview", str(ui_path)) is True
    assert settings.load_ui_bool("library.autoplay", str(ui_path)) is True
    store.close()


async def test_preview_refused_while_a_chain_is_live(device, tmp_path):
    store, _ = _make_library(tmp_path, NAMES)
    before_log = len(device.send_sound_current_log)
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        allow_write=True,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        screen = await _open(pilot, app, store)
        screen._chain_live = True
        await pilot.press("l")
        await pilot.pause()
        assert _is_refused(screen)
        assert "chain is live" in _status(screen).lower()
        assert len(device.send_sound_current_log) == before_log
    store.close()


async def test_auto_preview_stays_quiet_while_a_chain_is_live(device, tmp_path):
    store, _ = _make_library(tmp_path, NAMES)
    before_log = len(device.send_sound_current_log)
    app = EnsqsqedApp(
        device,
        catalog=cat.empty(),
        library=store,
        allow_write=True,
        favorites=fav.Favorites(str(tmp_path / "favorites.db")),
    )
    async with app.run_test() as pilot:
        screen = await _open(pilot, app, store)
        await pilot.press("a")
        await pilot.pause()
        screen._chain_live = True
        before_status = _status(screen)
        await pilot.press("down")
        await pilot.pause()
        await pilot.pause(delay=0.7)
        assert _status(screen) == before_status
        assert len(device.send_sound_current_log) == before_log
    store.close()
