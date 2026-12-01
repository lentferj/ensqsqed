# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# The wire protocol is transcribed as data from Ensoniq's MIDI System
# Exclusive Implementation Specification version 1.43, printed as
# Appendix A of the SQ-1 Musician's Manual, and checked against 116 dump
# files produced by three instruments. The transport layer is ported from
# the sibling p2ked, x5ded, kwsed, rxved, nanosyned and emorphed projects.
#
# ensqsqed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)

"""The browser. Every fixture is invented; no MIDI port is ever opened."""

import ast
import os

import pytest

from textual.widgets import DataTable, Label
from vinsynlib.ui.confirm import ConfirmScreen
from vinsynlib.ui.hints import KeyHints
from vinsynlib.ui.library import LibraryScreen

from sq import banks
from sq import catalog as cat
from sq import config
from sq import favorites as fav
from sq import syxdb
from ensqsqed.app import VIEW_ALL_FAVOURITES, EnsqsqedApp
from ensqsqed.demo import DemoDevice
from ensqsqed.fx import TYPE_CHANGE_WARNING
from ensqsqed.remote import SELECT_SOUND


@pytest.fixture
def app():
    return EnsqsqedApp(DemoDevice(), catalog=cat.empty())


class TestStartup:
    async def test_both_panes_fill(self, app):
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app.query_one("#bank-table").row_count == len(banks.GROUPS)
            assert app.query_one("#slot-table").row_count == banks.SOUNDS_PER_GROUP


class TestSlotBrowserColumns:
    async def test_has_pc_column_with_key_pc(self, app):
        async with app.run_test() as pilot:
            await pilot.pause()
            table = app.query_one("#slot-table")
            keys = [c.key.value for c in table.ordered_columns]
            assert "pc" in keys
            assert "num" in keys
            assert "sel" in keys

    async def test_internal_row_shows_zero_based_slot_and_program_change(self, app):
        async with app.run_test() as pilot:
            await pilot.pause()
            table = app.query_one("#slot-table")
            assert table.get_cell("INT:001", "num") == "00"
            assert table.get_cell("INT:001", "pc") == "00"

    async def test_drum_kit_row_shows_zero_based_slot_and_program_change(self, app):
        async with app.run_test() as pilot:
            await pilot.pause()
            app._fill("DRUM")
            await pilot.pause()
            table = app.query_one("#slot-table")
            assert table.get_cell("DRUM:001", "num") == "00"
            assert table.get_cell("DRUM:001", "pc") == "80"


class TestTheConfirmationsFitTheirDialog:
    """A long confirmation's whole sentence has to be readable.

    The shared modal puts its prompt in a Label with no width, so a
    sentence longer than the 60-column dialog laid out at its full
    length and the dialog clipped the end -- the FX type-change warning
    and the catalog warnings all lost their last clause that way.
    Ensqsqed's stylesheet constrains the label to the dialog.
    """

    async def test_the_fx_type_change_warning_wraps(self, app):
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            app.push_screen(ConfirmScreen(TYPE_CHANGE_WARNING))
            await pilot.pause()
            dialog = app.screen.query_one("#confirm-dialog")
            prompt = app.screen.query_one("#confirm-prompt", Label)
            assert prompt.region.width <= dialog.content_region.width
            assert prompt.region.right <= dialog.content_region.right
            assert prompt.region.height > 1, "the sentence is on more than one line"


class TestTheLegendStaysCapped:
    """The shared legend's cap is four lines; the stylesheet agrees.

    At a hundred columns the whole legend fits in four lines and is shown
    unchanged. Narrower, the widget cuts on hint boundaries and ends with
    the MORE pointer, and the four-line CSS clamp lets that last line
    through instead of clipping it the way the old three-line clamp did.
    """

    async def test_the_whole_legend_fits_at_a_hundred_columns(self, app):
        async with app.run_test(size=(100, 24)) as pilot:
            await pilot.pause()
            hints = app.query_one(KeyHints)
            text = str(hints.render())
            assert 1 < len(text.split("\n")) <= 4
            assert hints.size.height <= 4
            assert "z undo" in text
            assert "w write gate" in text

    async def test_a_narrow_legend_ends_with_more(self, app):
        async with app.run_test(size=(60, 24)) as pilot:
            await pilot.pause()
            hints = app.query_one(KeyHints)
            lines = str(hints.render()).split("\n")
            assert len(lines) == 4
            assert lines[-1].endswith(KeyHints.MORE)
            assert hints.size.height == 4


class TestCursorIsSilent:
    """The property that decides whether this can sit open next to a
    running sequencer."""

    async def test_moving_in_the_slot_pane_sends_nothing(self, app):
        async with app.run_test() as pilot:
            await pilot.pause()
            app.query_one("#slot-table").focus()
            for _ in range(12):
                await pilot.press("down")
            await pilot.press("end")
            await pilot.pause()
            assert app.device.selected_log == []

    async def test_moving_between_groups_sends_nothing(self, app):
        async with app.run_test() as pilot:
            await pilot.pause()
            app.query_one("#bank-table").focus()
            for _ in range(len(banks.GROUPS) + 2):
                await pilot.press("down")
            await pilot.pause()
            assert app.device.selected_log == []

    async def test_reading_names_sends_no_program_change(self, app):
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("r")
            for _ in range(20):
                await pilot.pause()
            assert app.device.selected_log == []


class TestSelectionSendsTheGroupFirst:
    """A program change means nothing on this instrument until a selector
    has said which group it is about."""

    async def test_enter_selects(self, app):
        async with app.run_test() as pilot:
            await pilot.pause()
            app.query_one("#slot-table").focus()
            await pilot.press("enter")
            for _ in range(8):
                await pilot.pause()
            assert len(app.device.selected_log) == 1

    async def test_a_drum_kit_is_selected_without_a_selector(self, app):
        async with app.run_test() as pilot:
            await pilot.pause()
            app._fill("DRUM")
            await pilot.pause()
            app.query_one("#slot-table").focus()
            await pilot.press("enter")
            for _ in range(8):
                await pilot.pause()
            slot, _ = app.device.selected_log[0]
            assert slot.group_id == "DRUM"
            assert not slot.needs_selector
            assert len(banks.select_messages(slot)) == 1

    async def test_a_card_sound_is_selected_with_one(self, app):
        async with app.run_test() as pilot:
            await pilot.pause()
            app._fill("CARDB")
            await pilot.pause()
            app.query_one("#slot-table").focus()
            await pilot.press("enter")
            for _ in range(8):
                await pilot.pause()
            slot, _ = app.device.selected_log[0]
            assert slot.needs_selector
            assert [msg[1] for msg in banks.select_messages(slot)] == [
                slot.group.selector,
                slot.program_change,
            ]

    async def test_two_selections_in_a_row_send_one(self):
        app = EnsqsqedApp(DemoDevice(latency=0.5), catalog=cat.empty())
        async with app.run_test() as pilot:
            await pilot.pause()
            app.query_one("#slot-table").focus()
            await pilot.pause()
            app.action_select()
            app.action_select()
            for _ in range(60):
                await pilot.pause()
            assert len(app.device.selected_log) == 1


class TestOnlyInternalCanBeRead:
    async def test_internal_fills_the_catalog(self, app):
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("r")
            for _ in range(30):
                await pilot.pause()
            assert app.catalog.live_name("INT", 1) is not None

    async def test_the_other_groups_are_refused_before_anything_is_sent(self, app):
        """They have no dump request of any kind."""
        async with app.run_test() as pilot:
            await pilot.pause()
            for group_id in ("ROM", "CARDA", "CARDB", "DRUM"):
                app._fill(group_id)
                await pilot.pause()
                await pilot.press("r")
                for _ in range(6):
                    await pilot.pause()
                assert app.catalog.live_name(group_id, 1) is None

    async def test_the_dump_numbers_from_zero_and_the_unit_from_one(self, app):
        """The catalog keys on what the unit shows."""
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("r")
            for _ in range(30):
                await pilot.pause()
            assert app.catalog.live_name("INT", 0) is None, (
                "sound 0 of the dump is shown as 001"
            )
            assert app.catalog.live_name("INT", 80) is not None


class TestFavouritesActOnTheRowNotThePane:
    async def test_f_uses_the_rows_own_group(self, tmp_path):
        store = fav.Favorites(str(tmp_path / "f.db"))
        store.add("CARDA", 5, name="Invented", rating=3)
        app = EnsqsqedApp(DemoDevice(), catalog=cat.empty(), favorites=store)
        async with app.run_test() as pilot:
            await pilot.pause()
            app.view_mode = VIEW_ALL_FAVOURITES
            app._fill("INT")  # pane elsewhere; row is CARDA 5
            await pilot.pause()
            assert [(e.bank_id, e.number) for e in app._current] == [("CARDA", 5)]
            app.query_one("#slot-table").focus()
            await pilot.press("f")
            for _ in range(4):
                await pilot.pause()
            assert store.get("INT", 5) is None, "favourited the wrong group"
            assert store.get("CARDA", 5) is None
        store.close()


class TestTheChannelIsRemembered:
    """`c` writes the chosen channel to config.toml.

    The import that did the writing once named a module (`nano`) that does
    not exist, so every call raised ModuleNotFoundError instead of saving.
    """

    def test_remembering_a_channel_persists_it(self, tmp_path):
        path = str(tmp_path / "config.toml")
        app = EnsqsqedApp(DemoDevice(), catalog=cat.empty(), config_path=path)
        app._remember_channel(9)
        assert config.load_channel(path) == 9


class TestStructuralRules:
    def _workers(self):
        path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "ensqsqed",
            "app.py",
        )
        with open(path, encoding="utf-8") as handle:
            tree = ast.parse(handle.read())
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef):
                continue
            if any(
                (isinstance(d, ast.Call) and getattr(d.func, "id", "") == "work")
                or getattr(d, "id", "") == "work"
                for d in node.decorator_list
            ):
                yield node

    def _library_workers(self):
        # The old ``ensqsqed/library.py`` is now a thin re-export; the
        # shared screen lives in ``ensqsqed/syxdbui.py`` and its device
        # adapters in ``ensqsqed/syxdblib.py``. Both are scanned so a
        # worker added to either half of the shared path is caught.
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for filename in ("syxdbui.py", "syxdblib.py"):
            path = os.path.join(root, "ensqsqed", filename)
            with open(path, encoding="utf-8") as handle:
                tree = ast.parse(handle.read())
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef):
                    continue
                if any(
                    (isinstance(d, ast.Call) and getattr(d.func, "id", "") == "work")
                    or getattr(d, "id", "") == "work"
                    for d in node.decorator_list
                ):
                    yield node

    def test_there_are_workers_to_check(self):
        assert list(self._workers())

    def test_no_worker_touches_the_store_or_the_catalog(self):
        offenders = []
        for node in self._workers():
            for inner in ast.walk(node):
                if (
                    isinstance(inner, ast.Attribute)
                    and inner.attr in ("favorites", "catalog")
                    and isinstance(inner.value, ast.Name)
                    and inner.value.id == "self"
                ):
                    offenders.append(node.name)
        assert not offenders, (
            f"worker(s) {sorted(set(offenders))} reach self.favorites or "
            f"self.catalog; workers do MIDI and hand off"
        )

    def test_no_worker_sets_the_busy_flag_itself(self):
        offenders = []
        for node in self._workers():
            for inner in ast.walk(node):
                if (
                    isinstance(inner, ast.Assign)
                    and any(
                        isinstance(t, ast.Attribute) and t.attr == "_busy"
                        for t in inner.targets
                    )
                    and getattr(inner.value, "value", None) is True
                ):
                    offenders.append(node.name)
        assert not offenders, f"worker(s) {offenders} set _busy themselves"

    def test_the_shared_library_path_has_no_workers(self):
        """The shared screen reads the store on the main thread and the
        adapters do device I/O synchronously in the caller's thread, so
        no ``@work`` worker exists in ``ensqsqed/syxdbui.py`` or
        ``ensqsqed/syxdblib.py`` to break the store/gate rules. The
        check still fails if someone adds one, which is the point of
        keeping the no-touch / no-busy scans below even though they are
        currently vacuous.
        """
        assert list(self._library_workers()) == []

    def test_no_library_worker_touches_the_store_or_the_catalog(self):
        offenders = []
        for node in self._library_workers():
            for inner in ast.walk(node):
                if (
                    isinstance(inner, ast.Attribute)
                    and inner.attr in ("library", "favorites", "catalog", "_library")
                    and isinstance(inner.value, ast.Name)
                    and inner.value.id == "self"
                ):
                    offenders.append(node.name)
        assert not offenders, (
            f"library worker(s) {sorted(set(offenders))} reach a store; "
            f"workers do MIDI and hand off"
        )

    def test_no_library_worker_sets_the_busy_flag_itself(self):
        offenders = []
        for node in self._library_workers():
            for inner in ast.walk(node):
                if (
                    isinstance(inner, ast.Assign)
                    and any(
                        isinstance(t, ast.Attribute) and t.attr == "_busy"
                        for t in inner.targets
                    )
                    and getattr(inner.value, "value", None) is True
                ):
                    offenders.append(node.name)
        assert not offenders, f"library worker(s) {offenders} set _busy themselves"


class TestDeviceInfo:
    """`i` asks the unit who it is -- and must not crash the app."""

    async def test_pressing_i_does_not_release_an_unheld_lock(self, app):
        """The exchange is claimed by the action, released by the worker.

        The first version started the worker without acquiring the lock,
        so its ``finally`` released a lock nobody held: the app crashed
        with "release unlocked lock" on the first press of ``i``.
        """
        import time as clock

        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("i")
            for _ in range(100):
                await pilot.pause()
                if not app._exchange.locked():
                    break
            # The worker finished and released what the action took: an
            # unbalanced release would have raised inside the worker and
            # the lock would still be held.
            assert app._exchange.locked() is False


class TestTheScanRefreshesInternalToo:
    """``S`` must not leave INT stale behind the groups it scans.

    A stale INT and the factory ROM bank carry the same names, so an
    unrefreshed INT makes ROM look as though it were reading INT.  The
    scan reads INT by its fast dump and adopts it beside the slow groups.
    """

    async def test_a_scan_adopts_the_internal_names(self, app, monkeypatch):
        from ensqsqed import app as app_module
        from ensqsqed.demo import demo_name

        monkeypatch.setattr(app_module, "SCAN_SETTLE", 0.0)
        app.catalog.set_live_name("INT", 1, "stale before the scan")
        taps = []
        app.device.tap_button = lambda number, hold=0.12: taps.append(number)

        async with app.run_test() as pilot:
            await pilot.pause()
            app.action_scan_device()
            await pilot.pause()
            await pilot.press("y")  # the scan confirmation
            for _ in range(4000):
                if not app._scanning:
                    break
                await pilot.pause()

            assert not app._scanning
            assert app.catalog.live_name("INT", 1) == demo_name("INT", 0)
            # The scan must leave Select Preset for Select Sound, or the
            # program changes select presets and every group looks stuck.
            assert taps[0] == SELECT_SOUND

    async def test_scan_confirmation_names_S_as_the_stop_key(self, app):
        async with app.run_test() as pilot:
            await pilot.pause()
            app.action_scan_device()
            await pilot.pause()
            prompt = app.screen.query_one("#confirm-prompt", Label)
            text = str(prompt.render())
            assert "Press S again" in text
            assert "ctrl+r" not in text

    async def test_r_on_a_group_without_a_dump_scans_just_that_group(
        self, app, monkeypatch
    ):
        from ensqsqed import app as app_module

        monkeypatch.setattr(app_module, "SCAN_SETTLE", 0.0)
        app.catalog.set_live_name("INT", 1, "leave INT alone")

        async with app.run_test() as pilot:
            await pilot.pause()
            app._fill("CARDA")
            app.action_read_names()
            await pilot.pause()
            prompt = app.screen.query_one("#confirm-prompt", Label)
            text = str(prompt.render())
            assert "Card A" in text
            assert "no bank dump request" in text

            await pilot.press("y")
            for _ in range(2000):
                if not app._scanning:
                    break
                await pilot.pause()

            assert not app._scanning
            assert app.catalog.live_name("CARDA", 1) is not None
            assert app.catalog.live_name("INT", 1) == "leave INT alone"


class _PresetStub:
    """A device that only answers the all-presets read."""

    channel = 0

    def __init__(self) -> None:
        self.calls = 0
        self.payload = object()

    def read_all_presets(self, *, timeout=None):
        self.calls += 1
        return self.payload


class TestThePresetBankIsReadInTheBackground:
    """Startup warms the preset cache on a worker, not the UI thread."""

    async def test_the_cache_is_filled_after_startup(self):
        stub = _PresetStub()
        app = EnsqsqedApp(stub, catalog=cat.empty(), read_names_at_startup=True)
        async with app.run_test() as pilot:
            await pilot.pause()
            app._startup_read_presets()
            for _ in range(300):
                if app._all_dump is stub.payload:
                    break
                await pilot.pause()

            assert app._all_dump is stub.payload
            assert stub.calls == 1


class TestAnImportedBankIsPersisted:
    """The sidecar must not keep the pre-import names for the next launch."""

    async def test_the_sidecar_is_rewritten(self, app, tmp_path):
        import json
        from pathlib import Path

        app._live_names_path = str(tmp_path / "catalog.livenames")
        async with app.run_test() as pilot:
            await pilot.pause()
            app._adopt_bank_names("INT", {0: "Ascension", 1: "Waterspace"})
            await pilot.pause()

        saved = json.loads(Path(app._live_names_path).read_text(encoding="utf-8"))
        assert saved["INT:001"] == "Ascension"
        assert saved["INT:002"] == "Waterspace"
        assert app.catalog.live_name("INT", 1) == "Ascension"


class TestLibraryOpen:
    """Pressing ``L`` opens the shared library screen with the app's store."""

    async def test_pressing_L_opens_shared_library_screen(self, tmp_path):
        from ensqsqed.demo import DemoDevice

        store = syxdb.SyxLibrary(str(tmp_path / "library.db"))
        favorites = fav.Favorites(str(tmp_path / "favorites.db"))
        app = EnsqsqedApp(
            DemoDevice(),
            catalog=cat.empty(),
            library=store,
            favorites=favorites,
            config_path=str(tmp_path / "config.toml"),
        )
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("L")
            await pilot.pause()
            assert isinstance(app.screen, LibraryScreen)
            assert app.screen._library is store
            await pilot.press("q")
            await pilot.pause()
            assert not isinstance(app.screen, LibraryScreen)
        store.close()
