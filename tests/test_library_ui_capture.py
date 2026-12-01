# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.

"""TUI tests for capturing INT sounds into the sysex library.

These drive the shared :class:`vinsynlib.ui.library.LibraryScreen` through
:func:`ensqsqed.syxdbui.build_library_screen`, so the device adapters and
the shared insert chain are the ones exercised.  A DemoDevice with an
invented bank and no port is used throughout.
"""

from __future__ import annotations

import ast
import os

import pytest
from textual.widgets import Static

from ensqsqed.app import EnsqsqedApp
from ensqsqed.demo import DemoDevice
from ensqsqed.syxdbui import build_library_screen
from sq import catalog as cat
from sq import favorites as favmod
from sq import messages as m
from sq import syxdb

SOUNDS = 80


def _record(slot: int) -> bytes:
    """A distinct synthetic record, with an invented name, for one slot."""
    raw = bytearray(m.SOUND_BYTES)
    m.encode_name(raw, f"Invented Tone {slot:02d}")
    raw[20] = slot  # sound bytes differ, so slots never self-duplicate
    return bytes(raw)


class CaptureDevice(DemoDevice):
    """A DemoDevice whose INT bank holds eighty invented records."""

    def __init__(self, *, missing: int | None = None) -> None:
        super().__init__()
        self.missing = missing
        self.requests: list[int] = []
        for slot in range(SOUNDS):
            self._banks["INT"][slot] = _record(slot)

    def select(self, target) -> None:
        if target.group_id == "INT" and target.number - 1 == self.missing:
            raise TimeoutError(f"no reply for INT slot {target.number - 1:03d}")
        super().select(target)
        self.requests.append(target.number - 1)


class BridgeLikeDevice(CaptureDevice):
    """A unit that answers the bridge's one-slot read all at once."""

    def backup_single_sound(self, group_id: str, slot: int) -> bytes:
        assert group_id == "INT"
        self.requests.append(slot)
        if slot == 2:
            return b"\x00" * 10
        return self._banks["INT"][slot]


@pytest.fixture
def device():
    return CaptureDevice()


@pytest.fixture
def library(tmp_path):
    store = syxdb.SyxLibrary(str(tmp_path / "library.db"))
    yield store
    store.close()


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


async def _until(pilot, predicate, tries=300):
    for _ in range(tries):
        await pilot.pause()
        if predicate():
            return True
    raise AssertionError("the app never reached the state the test waited for")


def _status(screen) -> str:
    return str(screen.query_one("#library-status").content)


async def test_capture_inserts_eighty_int_slots(device, library, tmp_path):
    app = EnsqsqedApp(device, catalog=cat.empty(), library=library)
    app._config_path = str(tmp_path / "config.toml")
    async with app.run_test() as pilot:
        screen = await _open(pilot, app)
        await pilot.press("c")
        await pilot.pause()
        await _pick_policy(pilot, 1)  # bypass
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        assert device.requests == list(range(SOUNDS))
        assert "captured 80" in _status(screen)
        assert app._exchange.locked() is False

    rows = library.list_records(order="id")
    assert [row.source_slot for row in rows] == list(range(SOUNDS))
    assert [row.name for row in rows] == [
        f"Invented Tone {slot:02d}" for slot in range(SOUNDS)
    ]
    for row in rows:
        assert row.source_kind == "device"
        assert row.source_label == "device"
        assert row.source_path == ""


async def test_the_policy_dialog_can_be_cancelled(device, library, tmp_path):
    app = EnsqsqedApp(device, catalog=cat.empty(), library=library)
    app._config_path = str(tmp_path / "config.toml")
    async with app.run_test() as pilot:
        await _open(pilot, app)
        await pilot.press("c")
        await pilot.pause()
        assert type(app.screen).__name__ == "ChoiceScreen"
        await pilot.press("escape")
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        assert library.count() == 0


async def test_a_failed_slot_is_named_and_skipped(tmp_path):
    device = CaptureDevice(missing=3)
    store = syxdb.SyxLibrary(str(tmp_path / "library.db"))
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    app._config_path = str(tmp_path / "config.toml")
    async with app.run_test() as pilot:
        screen = await _open(pilot, app)
        await pilot.press("c")
        await pilot.pause()
        await _pick_policy(pilot, 1)
        await pilot.pause()
        assert "INT slot 003" in _status(screen)
        assert "failed slot(s)" in _status(screen)

    rows = store.list_records(order="id")
    assert len(rows) == SOUNDS - 1
    assert 3 not in [row.source_slot for row in rows]
    assert 3 not in device.requests
    store.close()


async def test_a_malformed_record_is_named_from_the_bridge_style_read(tmp_path):
    device = BridgeLikeDevice()
    store = syxdb.SyxLibrary(str(tmp_path / "library.db"))
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    app._config_path = str(tmp_path / "config.toml")
    async with app.run_test() as pilot:
        screen = await _open(pilot, app)
        await pilot.press("c")
        await pilot.pause()
        await _pick_policy(pilot, 1)
        await pilot.pause()
        assert "INT slot 002: expected 204 bytes, got 10" in _status(screen)

    assert device.requests == list(range(SOUNDS))
    assert 2 not in [row.source_slot for row in store.list_records()]
    store.close()


async def test_annotations_are_copied_once_from_the_injected_store(
    device, library, tmp_path
):
    fav_path = str(tmp_path / "favorites.db")
    with favmod.Favorites(fav_path) as favourites:
        favourites.add(
            "INT",
            4,
            name="Invented Tone 03",
            rating=4,
            tags="warm, pad",
            note="from the main browser",
        )
    with favmod.Favorites(fav_path) as favourites:
        app = EnsqsqedApp(
            device, catalog=cat.empty(), library=library, favorites=favourites
        )
        app._config_path = str(tmp_path / "config.toml")
        async with app.run_test() as pilot:
            screen = await _open(pilot, app)
            await pilot.press("c")
            await pilot.pause()
            await _pick_policy(pilot, 1)
            await pilot.pause()
            assert "captured 80" in _status(screen)

    # screen reference not available outside; recompute via library
    rows = {row.source_slot: row for row in library.list_records()}
    copied = rows[3]
    assert (copied.favourite, copied.rating, copied.tags, copied.note) == (
        True,
        4,
        "warm, pad",
        "from the main browser",
    )
    plain = rows[4]
    assert (plain.favourite, plain.rating, plain.tags, plain.note) == (
        False,
        0,
        "",
        "",
    )
    with favmod.Favorites(fav_path) as favourites:
        favourites.set_rating("INT", 4, 1)
        favourites.set_tags("INT", 4, "changed")
    changed = next(row for row in library.list_records() if row.source_slot == 3)
    assert changed.rating == 4
    assert changed.tags == "warm, pad"


async def test_no_injected_favourites_opens_no_store(
    device, library, tmp_path, monkeypatch
):
    def _no_store(*_args, **_kwargs):
        raise AssertionError("capture must not open the real favourites store")

    monkeypatch.setattr(favmod, "Favorites", _no_store)
    app = EnsqsqedApp(device, catalog=cat.empty(), library=library)
    app._config_path = str(tmp_path / "config.toml")
    async with app.run_test() as pilot:
        screen = await _open(pilot, app)
        await pilot.press("c")
        await pilot.pause()
        await _pick_policy(pilot, 1)
        await pilot.pause()
        assert "captured 80" in _status(screen)
    for row in library.list_records():
        assert (row.favourite, row.rating, row.tags, row.note) == (
            False,
            0,
            "",
            "",
        )


async def test_auto_discard_skips_a_full_duplicate(device, library, tmp_path):
    library.insert_record(
        _record(3),
        source_kind="seed",
        source_path="",
        source_slot=3,
        source_label="seed",
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=library)
    app._config_path = str(tmp_path / "config.toml")
    async with app.run_test() as pilot:
        screen = await _open(pilot, app)
        await pilot.press("c")
        await pilot.pause()
        await _pick_policy(pilot, 2)  # discard full
        await pilot.pause()
        assert "skipped 1" in _status(screen)
    captured = [row for row in library.list_records() if row.source_kind == "device"]
    assert len(captured) == SOUNDS - 1
    assert 3 not in [row.source_slot for row in captured]


async def test_manual_policy_asks_per_hit(device, library, tmp_path):
    library.insert_record(
        _record(3),
        source_kind="seed",
        source_path="",
        source_slot=3,
        source_label="seed",
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=library)
    app._config_path = str(tmp_path / "config.toml")
    async with app.run_test() as pilot:
        await _open(pilot, app)
        await pilot.press("c")
        await pilot.pause()
        await _pick_policy(pilot, 0)  # per hit
        await _until(pilot, lambda: type(app.screen).__name__ == "_ImportConfirmScreen")
        assert "Invented Tone 03" in str(
            app.screen.query_one("#confirm-prompt").content
        )
        await pilot.press("y")
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
    captured = [row for row in library.list_records() if row.source_kind == "device"]
    assert len(captured) == SOUNDS


async def test_busy_before_the_policy_dialog_is_refused(device, library, tmp_path):
    app = EnsqsqedApp(device, catalog=cat.empty(), library=library)
    app._config_path = str(tmp_path / "config.toml")
    async with app.run_test() as pilot:
        screen = await _open(pilot, app)
        assert app._exchange.acquire(blocking=False)
        try:
            await pilot.press("c")
            await pilot.pause()
            assert type(app.screen).__name__ == "LibraryScreen"
            assert "busy" in _status(screen)
            assert device.requests == []
            assert screen.chain_live is False
        finally:
            app._exchange.release()


async def test_close_is_refused_while_a_chain_is_live(device, library, tmp_path):
    app = EnsqsqedApp(device, catalog=cat.empty(), library=library)
    app._config_path = str(tmp_path / "config.toml")
    async with app.run_test() as pilot:
        screen = await _open(pilot, app)
        screen._chain_live = True
        screen.action_close()
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        assert "chain" in _status(screen).lower()
        screen._chain_live = False


def test_the_capture_adapter_only_does_device_io():
    """The shared screen has no worker; the capture adapter runs
    synchronously in the caller's thread, so the safety check now targets
    ``EnsCaptureSource.items`` in ``ensqsqed/syxdblib.py`` instead of the
    deleted ``_capture_worker``. It must still never reach the store, the
    chain state or the busy flag; the favourites read is the adapter's
    designed seam and is allowed.
    """
    path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "ensqsqed",
        "syxdblib.py",
    )
    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    classes = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name == "EnsCaptureSource"
    ]
    assert len(classes) == 1
    methods = [
        node
        for node in ast.walk(classes[0])
        if isinstance(node, ast.FunctionDef) and node.name == "items"
    ]
    assert len(methods) == 1
    node = methods[0]
    forbidden = {
        "_library",
        "insert_record",
        "find_matches",
        "discard",
        "_chain_live",
        "_busy",
    }
    offenders = [
        inner.attr
        for inner in ast.walk(node)
        if isinstance(inner, ast.Attribute)
        and isinstance(inner.value, ast.Name)
        and inner.value.id == "self"
        and inner.attr in forbidden
    ]
    assert not offenders, f"the capture adapter reaches {sorted(set(offenders))}"
    names = {inner.attr for inner in ast.walk(node) if isinstance(inner, ast.Attribute)}
    assert "_exchange" in names
