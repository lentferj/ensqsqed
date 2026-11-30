# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.

"""TUI tests for capturing INT sounds into the sysex library.

`c` opens the same three-way duplicate-policy picker the file import uses,
then a worker reads the eighty INT slots with the app's exchange held. The
worker is device I/O only; the main thread copies the favourites annotations
and chains the insert run. The unit here is a DemoDevice with an invented
bank and no port, so a test can never reach hardware or the user's own
favourites database.
"""

from __future__ import annotations

import ast
import os

import pytest

from ensqsqed.app import EnsqsqedApp
from ensqsqed.demo import DemoDevice
from ensqsqed.library import LibraryScreen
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
    """A DemoDevice whose INT bank holds eighty invented records.

    It answers only the two primitives the capture worker is allowed to
    use: select, then read the current sound. One slot can be told to stay
    silent -- the outcome a capture has to name rather than invent bytes
    for. There is no write primitive here at all.
    """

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
    """A unit that answers the bridge's one-slot read all at once.

    It is the CLI capture's shape: select, settle and read are behind one
    call. One slot returns a short record instead of silent, so the worker
    has to name the malformed read and leave no row for it.
    """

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


async def _open_library(pilot, app):
    await pilot.pause()
    await pilot.press("L")
    await pilot.pause()
    assert type(app.screen).__name__ == "LibraryScreen"
    return app.screen


async def _choose_policy(pilot, index):
    """Answer the three-way duplicate picker (default: decide per hit)."""
    screen = pilot.app.screen
    assert type(screen).__name__ == "ChoicePicker"
    for _ in range(2 - index):
        await pilot.press("up")
        await pilot.pause()
    await pilot.press("enter")
    await pilot.pause()


async def _wait_until(pilot, predicate, tries=300):
    """Give a worker thread and its callback time to land, without timers."""
    for _ in range(tries):
        await pilot.pause()
        if predicate():
            return True
    return False


def _status(screen) -> str:
    return str(screen.query_one("#library-status").content)


async def test_capture_inserts_eighty_int_slots(device, library):
    """A bypass capture fills the library with the invented INT bank."""
    app = EnsqsqedApp(device, catalog=cat.empty(), library=library)
    async with app.run_test() as pilot:
        screen = await _open_library(pilot, app)
        await pilot.press("c")
        await pilot.pause()
        await _choose_policy(pilot, 0)  # bypass
        assert await _wait_until(pilot, lambda: library.count() == SOUNDS)
        assert type(app.screen).__name__ == "LibraryScreen"
        assert device.requests == list(range(SOUNDS))
        assert "inserted 80" in _status(screen)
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


async def test_the_policy_dialog_can_be_cancelled(device, library):
    """Cancelling the policy screen sends nothing and opens the chain again."""
    app = EnsqsqedApp(device, catalog=cat.empty(), library=library)
    async with app.run_test() as pilot:
        await _open_library(pilot, app)
        await pilot.press("c")
        await pilot.pause()
        assert type(app.screen).__name__ == "ChoicePicker"
        await pilot.press("escape")
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        assert device.requests == []
        assert library.count() == 0


async def test_a_failed_slot_is_named_and_skipped(tmp_path):
    """A silent slot keeps its place in the report but gets no invented row."""
    device = CaptureDevice(missing=3)
    store = syxdb.SyxLibrary(str(tmp_path / "library.db"))
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    async with app.run_test() as pilot:
        screen = await _open_library(pilot, app)
        await pilot.press("c")
        await pilot.pause()
        await _choose_policy(pilot, 0)
        assert await _wait_until(pilot, lambda: store.count() == SOUNDS - 1)
        text = _status(screen)
        assert "INT slot 003" in text
        assert "failed:" in text

    rows = store.list_records(order="id")
    assert len(rows) == SOUNDS - 1
    assert 3 not in [row.source_slot for row in rows]
    assert 3 not in device.requests
    store.close()


async def test_a_malformed_record_is_named_from_the_bridge_style_read(tmp_path):
    """One-slot reads and byte-count checks share the same failure path."""
    device = BridgeLikeDevice()
    store = syxdb.SyxLibrary(str(tmp_path / "library.db"))
    app = EnsqsqedApp(device, catalog=cat.empty(), library=store)
    async with app.run_test() as pilot:
        screen = await _open_library(pilot, app)
        await pilot.press("c")
        await pilot.pause()
        await _choose_policy(pilot, 0)
        assert await _wait_until(pilot, lambda: store.count() == SOUNDS - 1)
        assert "INT slot 002: expected 204 bytes, got 10" in _status(screen)

    assert device.requests == list(range(SOUNDS))
    assert 2 not in [row.source_slot for row in store.list_records()]
    store.close()


async def test_annotations_are_copied_once_from_the_injected_store(
    device, library, tmp_path
):
    """The favourites entry is a one-time copy, not a live link to the row."""
    fav_path = str(tmp_path / "favorites.db")
    with favmod.Favorites(fav_path) as favourites:
        # Favourites number slots from one: INT:04 is slot 3.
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
        async with app.run_test() as pilot:
            await _open_library(pilot, app)
            await pilot.press("c")
            await pilot.pause()
            await _choose_policy(pilot, 0)
            assert await _wait_until(pilot, lambda: library.count() == SOUNDS)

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
    # A later change in the favourites store cannot reach the library row.
    with favmod.Favorites(fav_path) as favourites:
        favourites.set_rating("INT", 4, 1)
        favourites.set_tags("INT", 4, "changed")
    changed = next(row for row in library.list_records() if row.source_slot == 3)
    assert changed.rating == 4
    assert changed.tags == "warm, pad"


async def test_no_injected_favourites_opens_no_store(device, library, monkeypatch):
    """A demo capture without a store must not open the real favourites."""

    def _no_store(*_args, **_kwargs):
        raise AssertionError("capture must not open the real favourites store")

    monkeypatch.setattr(favmod, "Favorites", _no_store)
    app = EnsqsqedApp(device, catalog=cat.empty(), library=library)
    async with app.run_test() as pilot:
        await _open_library(pilot, app)
        await pilot.press("c")
        await pilot.pause()
        await _choose_policy(pilot, 0)
        assert await _wait_until(pilot, lambda: library.count() == SOUNDS)
    for row in library.list_records():
        assert (row.favourite, row.rating, row.tags, row.note) == (
            False,
            0,
            "",
            "",
        )


async def test_auto_discard_skips_a_full_duplicate(device, library):
    """A captured sound already in the library is skipped under discard."""
    library.insert_record(
        _record(3),
        source_kind="seed",
        source_path="",
        source_slot=3,
        source_label="seed",
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=library)
    async with app.run_test() as pilot:
        screen = await _open_library(pilot, app)
        await pilot.press("c")
        await pilot.pause()
        await _choose_policy(pilot, 1)
        assert await _wait_until(pilot, lambda: library.count() == SOUNDS)
        assert "skipped 1" in _status(screen)
    captured = [row for row in library.list_records() if row.source_kind == "device"]
    assert len(captured) == SOUNDS - 1
    assert 3 not in [row.source_slot for row in captured]


@pytest.mark.parametrize("answer, inserted", [("y", SOUNDS), ("n", SOUNDS - 1)])
async def test_manual_policy_asks_per_hit(device, library, answer, inserted):
    """The per-hit popup T9 built is reused for device hits, both ways."""
    library.insert_record(
        _record(3),
        source_kind="seed",
        source_path="",
        source_slot=3,
        source_label="seed",
    )
    app = EnsqsqedApp(device, catalog=cat.empty(), library=library)
    async with app.run_test() as pilot:
        await _open_library(pilot, app)
        await pilot.press("c")
        await pilot.pause()
        await _choose_policy(pilot, 2)  # decide per hit
        assert await _wait_until(
            pilot, lambda: type(app.screen).__name__ == "ConfirmScreen"
        )
        assert "Invented Tone 03" in str(
            app.screen.query_one("#confirm-prompt").content
        )
        await pilot.press(answer)
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
    captured = [row for row in library.list_records() if row.source_kind == "device"]
    assert len(captured) == inserted


async def test_busy_before_the_policy_dialog_is_refused(device, library):
    """A device action already in flight refuses `c` before any dialog."""
    app = EnsqsqedApp(device, catalog=cat.empty(), library=library)
    async with app.run_test() as pilot:
        screen = await _open_library(pilot, app)
        assert app._exchange.acquire(blocking=False)
        try:
            await pilot.press("c")
            await pilot.pause()
            assert type(app.screen).__name__ == "LibraryScreen"
            assert "busy" in _status(screen)
            assert device.requests == []
            assert app.screen._chain_live is False
        finally:
            app._exchange.release()


async def test_busyness_is_rechecked_after_the_policy_dialog(device, library):
    """A device action may start while the user is choosing a policy."""
    app = EnsqsqedApp(device, catalog=cat.empty(), library=library)
    async with app.run_test() as pilot:
        screen = await _open_library(pilot, app)
        await pilot.press("c")
        await pilot.pause()
        assert type(app.screen).__name__ == "ChoicePicker"
        assert app._exchange.acquire(blocking=False)
        try:
            await pilot.press("enter")  # decide per hit
            await pilot.pause()
            assert type(app.screen).__name__ == "LibraryScreen"
            assert "a device action started while you were choosing" in _status(screen)
            assert device.requests == []
            assert library.count() == 0
            assert screen._chain_live is False
        finally:
            app._exchange.release()


async def test_close_is_refused_while_a_capture_is_live(device, library):
    """The modal stays on screen even if close is asked for mid-chain."""
    app = EnsqsqedApp(device, catalog=cat.empty(), library=library)
    async with app.run_test() as pilot:
        screen = await _open_library(pilot, app)
        await pilot.press("c")
        await pilot.pause()
        assert type(app.screen).__name__ == "ChoicePicker"
        screen.action_close()
        await pilot.pause()
        assert type(app.screen).__name__ == "ChoicePicker"
        assert "capture in progress" in _status(screen)
        await pilot.press("escape")  # cancel; the screen is usable again
        await pilot.pause()
        assert type(app.screen).__name__ == "LibraryScreen"
        screen.action_close()
        await pilot.pause()
        assert type(app.screen).__name__ != "LibraryScreen"


def test_the_capture_worker_only_does_device_io():
    """The AST says the worker reaches no store and starts no chain itself."""
    path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "ensqsqed",
        "library.py",
    )
    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    workers = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "_capture_worker"
    ]
    assert len(workers) == 1
    node = workers[0]
    assert any(
        isinstance(d, ast.Call)
        and getattr(d.func, "id", "") == "work"
        and any(
            isinstance(kw.value, ast.Constant) and kw.value.value is True
            for kw in d.keywords
        )
        for d in node.decorator_list
    )
    forbidden = {
        "_library",
        "_favorites",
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
    assert not offenders, f"the capture worker reaches {sorted(set(offenders))}"
    names = {inner.attr for inner in ast.walk(node) if isinstance(inner, ast.Attribute)}
    assert {"call_from_thread", "_token_ok", "_exchange"} <= names
