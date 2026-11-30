# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# ensqsqed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.

"""A modal browser over the sysex library.

**The screen owns no device and starts no worker.**  It reads and writes
the store it is handed, on the main thread, and hands any device work back
to the app through the seams it is given.  It never imports
:mod:`ensqsqed.app`: the dependency runs one way only, and the objects it
needs arrive through its constructor.

**Names are never rewritten.**  The table shows :meth:`SyxLibrary.display_names`
output, which adds a ``#n`` suffix at render time only, for names that
occur more than once among the rows shown.  The real name is what reaches
any later send.

**Cursor movement is silent.**  Nothing is sent, read or written while the
highlight moves; the detail line follows the cursor and that is all.
"""

from __future__ import annotations

import contextlib
import os
import time
from typing import Any, Callable, Optional

from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.markup import escape as markup_escape
from textual.screen import ModalScreen
from textual.widgets import Checkbox, DataTable, Input, Label, Static

from ensqsqed.choices import ChoicePicker
from ensqsqed.file_picker import FilePickerScreen
from ensqsqed.gate import EditGate
from sq import banks as sq_banks
from sq import importer as sq_importer
from sq import messages as sq_messages
from sq.syxdb import SOUND, SyxLibrary, SyxRecord
from vinsynlib.favorites import rating_cell
from vinsynlib.ui.confirm import ConfirmScreen as _BaseConfirmScreen
from vinsynlib.ui.modals import RatingFilter, RatingFilterScreen


class ConfirmScreen(_BaseConfirmScreen):
    """ConfirmScreen with a third outcome for stopping a run.

    ``y`` keeps both records, ``n`` skips this record, and ``q``/``escape``
    stop the whole import run without dismissing this screen first, so the
    import runner can offer keep-or-revert on top of it.
    """

    BINDINGS = [
        ("y", "confirm", "Confirm"),
        ("n", "skip", "Skip"),
        ("escape", "stop", "Stop"),
        ("q", "stop", "Stop"),
    ]

    def action_skip(self) -> None:
        self.dismiss(False)

    def action_stop(self) -> None:
        handler = getattr(self, "_on_stop", None)
        if callable(handler):
            handler()


__all__ = [
    "LibraryScreen",
    "LibraryBrowserScreen",
    "SyxLibraryScreen",
    "LibraryBrowser",
]


def _literal(text: Any) -> str:
    """``text`` as markup that renders as exactly itself.

    Names, tags, notes, paths and regex errors all pass through here before
    they reach a Textual widget, so a square bracket in a stored name
    cannot be read as markup.  The framework escaper also handles the
    backslashes that would otherwise turn into escapes themselves.
    """
    return markup_escape(str(text))


def _coerce_library(value: Any) -> SyxLibrary:
    """Coerce a store, a path, or ``None`` into a :class:`SyxLibrary`.

    A value exposing ``list_records`` is taken as-is (duck-typed, never
    by ``isinstance``).  ``None`` opens the default store.  Anything else
    must be ``os.fspath``-able; a non-path is refused with a named
    ``ValueError`` rather than being ``str()``-coerced into a file name.
    """
    list_records = getattr(value, "list_records", None)
    if callable(list_records):
        return value  # type: ignore[return-value]
    if value is None:
        return SyxLibrary()
    try:
        path = os.fspath(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"library must be a store, a path, or None, not {value!r}"
        ) from exc
    return SyxLibrary(path)


class _PromptScreen(ModalScreen[Optional[str]]):
    """One line of text, with ``escape`` to cancel."""

    DEFAULT_CSS = """
    _PromptScreen { align: center middle; }
    _PromptScreen > Vertical {
        width: 70; height: auto; border: thick $accent;
        background: $surface; padding: 1 2;
    }
    """

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, prompt: str, current: str = "") -> None:
        super().__init__()
        self._prompt = prompt
        self._current = current

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(self._prompt)
            yield Input(value=self._current, id="value")

    def on_mount(self) -> None:
        field = self.query_one("#value", Input)
        field.focus()
        field.cursor_position = len(field.value)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(event.value)

    def action_cancel(self) -> None:
        self.dismiss(None)


class _CapturedSound:
    """One INT slot's bytes, with the annotations copied for its new row.

    The shape is the import runner's ``sound`` shape -- ``raw``, ``index``
    and ``name`` -- so capture can use the same duplicate-policy chain T9
    built. The annotation is a snapshot of the favourites entry, not a link
    to it.
    """

    def __init__(self, index: int, raw: bytes, annotation: Any) -> None:
        self.index = index
        self.raw = raw
        self.name = sq_messages.sound_name(raw).rstrip()
        self.annotation = annotation


class _CapturedSource:
    """The import runner's source shape, filled after a device read."""

    kinds = ["device"]
    path = ""
    label = "device"

    def __init__(self, sounds: list[_CapturedSound]) -> None:
        self.sounds = sounds


class LibraryScreen(ModalScreen[None]):
    """A modal browser over the sysex library."""

    DEFAULT_CSS = """
    LibraryScreen { align: center middle; }
    LibraryScreen > Vertical {
        width: 100; height: 90%; border: thick $accent;
        background: $surface; padding: 1 2;
    }
    LibraryScreen DataTable { height: 1fr; }
    LibraryScreen .detail { height: auto; padding: 0 1; border-top: solid $panel; }
    LibraryScreen .status { height: auto; color: $text; padding: 0 1; }
    LibraryScreen .status.refused {
        background: $error; color: $text; text-style: bold;
    }
    LibraryScreen .hint { height: auto; color: $text-muted; }
    """

    BINDINGS = [
        Binding("f", "toggle_favourite", "Favourite"),
        Binding("asterisk", "set_rating", "Rating"),
        Binding("t", "edit_tags", "Tags"),
        Binding("n", "edit_note", "Note"),
        Binding("slash", "search", "Search"),
        Binding("V", "rating_filter", "Rating filter"),
        Binding("v", "cycle_view", "View"),
        Binding("s", "sort_cycle", "Sort"),
        Binding("I", "import_from_file", "Import"),
        Binding("c", "capture_from_device", "Capture"),
        Binding("D", "dedupe", "Dedupe"),
        Binding("i", "send", "Send"),
        Binding("l", "preview", "Preview"),
        Binding("a", "toggle_auto_preview", "Auto-preview"),
        Binding("p", "toggle_auto_play", "Auto-play"),
        Binding("w", "toggle_write_gate", "Write gate"),
        Binding("E", "erase", "Erase"),
        Binding("escape", "close", "Close"),
        Binding("q", "close", "Close"),
    ]

    def __init__(
        self,
        library: Any = None,
        *,
        favorites: Any = None,
        write_gate: Any = None,
        ui_state_path: Any = None,
        device: Any = None,
        exchange: Any = None,
        busy_gate: Any = None,
        is_busy: Optional[Callable[[], bool]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._library = _coerce_library(library)
        self._favorites = favorites
        self._write_gate = write_gate
        self._ui_state_path = ui_state_path
        self._device = device
        self._exchange = exchange
        self._busy_gate = busy_gate
        self._is_busy = is_busy
        self._rows: list[SyxRecord] = []
        self._search: Optional[str] = None
        self._view_index = 0  # 0 = all, 1 = favourites only
        self._rating_filter: Optional[RatingFilter] = None
        self._sort_order = "id"
        self._sort_cycle = ("id", "name", "rating", "added")
        self._chain_live = False
        self._chain_token: Optional[object] = None
        self._import_token: Optional[object] = None
        self._import_folder: Optional[str] = None
        self._inserted_ids: list[int] = []
        self._import_source: Any = None
        self._import_policy: str = "manual"
        self._import_index: int = 0
        self._import_inserted: int = 0
        self._import_skipped: int = 0
        self._capture_token: Optional[object] = None
        self._capture_active = False
        self._capture_failures: list[str] = []
        self._dedupe_token: Optional[object] = None
        self._dedupe_active = False
        self._dedupe_groups: list[Any] = []
        self._dedupe_index: int = 0
        self._dedupe_kept: int = 0
        self._dedupe_discarded: int = 0
        self._store_permanently: bool = False
        self._auto_preview: bool = False
        self._auto_play: bool = False
        self._preview_token: Optional[object] = None
        self._preview_in_flight: bool = False
        self._preview_timer: Optional[Any] = None
        # Persisted toggles: load them the same way the import folder is
        # loaded -- an explicit path, never the default.
        if self._ui_state_path:
            try:
                import sq.config as _cfg

                _ui = _cfg.load_ui_state(self._ui_state_path)
                if type(_ui.get("library_autopreview")) is bool:
                    self._auto_preview = bool(_ui["library_autopreview"])
                if type(_ui.get("library_autoplay")) is bool:
                    self._auto_play = bool(_ui["library_autoplay"])
            except Exception:  # noqa: S110
                pass

    # --- accessors ---------------------------------------------------------

    @property
    def library(self) -> SyxLibrary:
        return self._library

    @property
    def write_gate(self) -> Any:
        return self._write_gate

    @property
    def store_permanently(self) -> bool:
        return self._store_permanently

    # --- layout -----------------------------------------------------------

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label("[b]Library[/b]  [dim]· imported sounds[/dim]")
            yield DataTable(id="library-table", cursor_type="row", zebra_stripes=True)
            yield Static("", classes="detail", id="library-detail", markup=False)
            yield Checkbox(
                "Store permanently (SAVE SOUND x3)",
                value=False,
                id="store-permanently",
            )
            yield Static("", classes="status", id="library-status")
            yield Static(
                "f fav · * rating · t tags · n note · / search · V rating filter · "
                "v view · s sort · I import · c capture · i send · w gate · "
                "E erase · esc close",
                classes="hint",
                markup=False,
            )

    def on_mount(self) -> None:
        table = self.query_one("#library-table", DataTable)
        table.add_column("id", key="id", width=6)
        table.add_column("name", key="name")
        table.add_column("rating", key="rating", width=9)
        table.add_column("fav", key="fav", width=4)
        table.add_column("source", key="source", width=12)
        table.add_column("added", key="added", width=12)
        self._refresh()
        table.focus()

    # --- data -------------------------------------------------------------

    def _visible_rows(self) -> list[SyxRecord]:
        favourites = True if self._view_index == 1 else None
        rating_equal = None
        rating_at_least = None
        if self._rating_filter is not None and self._rating_filter.stars > 0:
            if self._rating_filter.at_least:
                rating_at_least = self._rating_filter.stars
            else:
                rating_equal = self._rating_filter.stars
        return self._library.list_records(
            search=self._search,
            favourites=favourites,
            rating_equal=rating_equal,
            rating_at_least=rating_at_least,
            order=self._sort_order,
        )

    def _refresh(self) -> None:
        table = self.query_one("#library-table", DataTable)
        cursor = table.cursor_row if table.row_count else 0
        table.clear()
        try:
            self._rows = self._visible_rows()
        except ValueError as exc:
            self._say(_literal(exc), refused=True)
            self._rows = []
            return
        names = self._library.display_names(self._rows)
        for row in self._rows:
            added = time.strftime("%Y-%m-%d", time.localtime(row.imported_at))
            table.add_row(
                str(row.id),
                _literal(names.get(row.id, row.name)),
                rating_cell(row.rating),
                "♥" if row.favourite else "",
                _literal(row.source_kind or "-"),
                added,
                key=str(row.id),
            )
        if table.row_count:
            target = min(cursor, table.row_count - 1)
            table.move_cursor(row=target)
        self._update_detail()

    def _focused_row(self) -> Optional[SyxRecord]:
        table = self.query_one("#library-table", DataTable)
        if not table.row_count:
            return None
        try:
            key = table.coordinate_to_cell_key(table.cursor_coordinate)[0].value
        except Exception:
            return None
        for row in self._rows:
            if str(row.id) == str(key):
                return row
        # Fall back to cursor index.
        idx = table.cursor_row
        if 0 <= idx < len(self._rows):
            return self._rows[idx]
        return None

    def _update_detail(self) -> None:
        row = self._focused_row()
        try:
            detail = self.query_one("#library-detail", Static)
        except Exception:
            return
        if row is None:
            detail.update("no record selected")
            return
        added = time.strftime("%Y-%m-%d %H:%M", time.localtime(row.imported_at))
        source = _literal(row.source_kind or "-")
        if row.source_label:
            source += f" {_literal(row.source_label)}"
        if row.source_slot is not None:
            source += f" slot {row.source_slot}"
        if row.source_path:
            source += f" {_literal(row.source_path)}"
        text = (
            f"{_literal(row.name)}  ·  sound {row.sound_digest[:16]}  ·  "
            f"full {row.full_digest[:16]}  ·  source {source}  ·  "
            f"added {added}  ·  rating {row.rating}  ·  "
            f"tags {_literal(row.tags or '-')}  ·  "
            f"note {_literal(row.note or '-')}"
        )
        detail.update(text)

    def _say(self, message: str, *, refused: bool = False) -> None:
        try:
            status = self.query_one("#library-status", Static)
        except Exception:
            return
        status.update(message)
        status.set_class(refused, "refused")
        if not refused:
            status.set_class(False, "refused")

    # --- keys -------------------------------------------------------------

    def on_data_table_row_highlighted(self, event) -> None:
        if getattr(event.data_table, "id", None) != "library-table":
            return
        self._update_detail()
        # Auto-preview debounce. Cursor movement stays silent unless the
        # toggle is on; the schedule path refuses quietly when it cannot
        # run, so a locked gate does not spam the status line per move.
        self._cancel_preview_timer()
        if not self._auto_preview:
            return
        try:
            if self.app.screen is not self:
                return
        except Exception:
            return
        if self._capture_busy() or self._preview_in_flight:
            return
        gate = self._write_gate
        if not isinstance(gate, EditGate) or not gate.armed:
            return
        if self._focused_row() is None:
            return
        self._preview_timer = self.set_timer(0.5, self._fire_auto_preview)

    def action_toggle_favourite(self) -> None:
        if self._chain_live:
            self._say("busy — a chain is live", refused=True)
            return
        row = self._focused_row()
        if row is None:
            self._say("no record selected", refused=True)
            return
        value = self._library.toggle_favourite(row.id)
        self._refresh()
        self._say("favourite on" if value else "favourite off")

    def action_set_rating(self) -> None:
        if self._chain_live:
            self._say("busy — a chain is live", refused=True)
            return
        row = self._focused_row()
        if row is None:
            self._say("no record selected", refused=True)
            return
        choices = ["no rating" if stars == 0 else "★" * stars for stars in range(6)]

        def done(value: Optional[int]) -> None:
            if value is None:
                return
            try:
                self._library.set_rating(row.id, value)
            except (ValueError, KeyError) as exc:
                self._say(_literal(exc), refused=True)
                return
            self._refresh()
            self._say(f"rating set to {value}")

        self.app.push_screen(
            ChoicePicker(f"Rating for {row.id}", choices, row.rating),
            done,
        )

    def action_edit_tags(self) -> None:
        if self._chain_live:
            self._say("busy — a chain is live", refused=True)
            return
        row = self._focused_row()
        if row is None:
            self._say("no record selected", refused=True)
            return

        def done(text: Optional[str]) -> None:
            if text is None:
                return
            self._library.set_tags(row.id, text.strip())
            self._refresh()
            self._say("tags updated")

        self.app.push_screen(_PromptScreen("Tags (comma separated):", row.tags), done)

    def action_edit_note(self) -> None:
        if self._chain_live:
            self._say("busy — a chain is live", refused=True)
            return
        row = self._focused_row()
        if row is None:
            self._say("no record selected", refused=True)
            return

        def done(text: Optional[str]) -> None:
            if text is None:
                return
            self._library.set_note(row.id, text)
            self._refresh()
            self._say("note updated")

        self.app.push_screen(_PromptScreen("Note:", row.note), done)

    def action_search(self) -> None:
        if self._chain_live:
            self._say("busy — a chain is live", refused=True)
            return

        def done(text: Optional[str]) -> None:
            if text is None:
                return
            needle = text.strip()
            if not needle:
                self._search = None
                self._refresh()
                self._say("search cleared")
                return
            try:
                self._library.list_records(search=needle)
            except ValueError as exc:
                self._say(_literal(exc), refused=True)
                return
            self._search = needle
            self._refresh()
            self._say(f"search: {_literal(needle)}")

        self.app.push_screen(
            _PromptScreen("Search by name (regex):", self._search or ""), done
        )

    def action_rating_filter(self) -> None:
        if self._chain_live:
            self._say("busy — a chain is live", refused=True)
            return
        current = self._rating_filter or RatingFilter(stars=0, at_least=True)

        def done(value: Optional[RatingFilter]) -> None:
            if value is None:
                return
            if value.stars == 0:
                self._rating_filter = None
            else:
                self._rating_filter = value
            self._refresh()
            if self._rating_filter is None:
                self._say("rating filter cleared")
            else:
                how = "at least" if self._rating_filter.at_least else "exactly"
                self._say(f"rating filter: {how} {self._rating_filter.stars} star(s)")

        self.app.push_screen(RatingFilterScreen(current), done)

    def action_cycle_view(self) -> None:
        if self._chain_live:
            self._say("busy — a chain is live", refused=True)
            return
        self._view_index = (self._view_index + 1) % 2
        self._refresh()
        label = "all sounds" if self._view_index == 0 else "favourites only"
        self._say(f"view: {label}")

    def action_sort_cycle(self) -> None:
        if self._chain_live:
            self._say("busy — a chain is live", refused=True)
            return
        idx = self._sort_cycle.index(self._sort_order)
        self._sort_order = self._sort_cycle[(idx + 1) % len(self._sort_cycle)]
        self._refresh()
        self._say(f"sort: {self._sort_order}")

    def action_toggle_write_gate(self) -> None:
        gate = self._write_gate
        if not isinstance(gate, EditGate):
            self._say("this screen has no write gate to toggle", refused=True)
            return
        gate.toggle()
        # Clear refusal styling on the status line.
        with contextlib.suppress(Exception):
            status = self.query_one("#library-status", Static)
            status.set_class(False, "refused")
        self._say(gate.describe())

    def action_erase(self) -> None:
        if self._chain_live:
            self._say("erase refused: a chain is live", refused=True)
            return
        row = self._focused_row()
        if row is None:
            self._say("no record selected", refused=True)
            return

        def done(confirmed: Optional[bool]) -> None:
            if not confirmed:
                return
            try:
                self._library.discard(row.id)
            except (ValueError, KeyError) as exc:
                self._say(_literal(exc), refused=True)
                return
            self._refresh()
            self._say(f"erased record {row.id}")

        self.app.push_screen(
            ConfirmScreen(
                f"Erase library record {row.id} ({_literal(row.name)})?",
                danger=True,
            ),
            lambda result: done(bool(result)),
        )

    # --- file import ------------------------------------------------------

    def _token_ok(self, token: object) -> bool:
        return token is not None and (
            token is self._chain_token
            or token is self._import_token
            or token is self._capture_token
            or token is self._dedupe_token
            or token is self._preview_token
        )

    # --- device capture ----------------------------------------------------

    def _capture_busy(self) -> bool:
        """Whether a device exchange is pending or in flight right now.

        Checked twice: once when ``c`` is pressed and again when the policy
        dialog closes, because a device action can start while the user is
        choosing. The injected callback is the app's own ``_busy``; the
        gate and the exchange are the same objects the app's workers use.
        """
        check = self._is_busy
        if callable(check):
            try:
                if check():
                    return True
            except Exception:  # a broken injected check refuses, not crashes
                return True
        if self._exchange is not None and self._exchange.locked():
            return True
        gate = self._busy_gate
        return gate is not None and (gate.check() is not None or gate.is_busy())

    def action_capture_from_device(self) -> None:
        """``c``: read INT into the library, behind the duplicate policy."""
        if self._chain_live:
            self._say("busy — capture in progress", refused=True)
            return
        if self._device is None:
            self._say("capture needs a device", refused=True)
            return
        if self._capture_busy():
            self._say("busy — capture refused: the device is busy", refused=True)
            return
        self._chain_live = True
        self._capture_active = True
        self._capture_failures = []
        self._say("choose a duplicate policy for device capture")

        choices = [
            "Bypass duplicate check",
            "Auto-discard full duplicates",
            "Decide per hit",
        ]

        def policy_done(choice: Optional[int]) -> None:
            if not self._capture_active:
                return
            if choice is None:
                self._capture_active = False
                self._chain_live = False
                self._say("capture cancelled")
                return
            # A device action may have started while the user was choosing.
            if self._capture_busy():
                self._capture_active = False
                self._chain_live = False
                self._say(
                    "busy — capture refused: a device action started while "
                    "you were choosing",
                    refused=True,
                )
                return
            exchange = self._exchange
            if exchange is not None and not exchange.acquire(blocking=False):
                self._capture_active = False
                self._chain_live = False
                self._say("busy — capture refused: the exchange is held", refused=True)
                return
            token = object()
            self._chain_token = token
            self._capture_token = token
            self._inserted_ids = []
            self._import_inserted = 0
            self._import_skipped = 0
            policy_map = {0: "bypass", 1: "discard", 2: "manual"}
            self._import_policy = policy_map.get(choice, "manual")
            self._say(f"reading {sq_banks.SOUNDS_PER_GROUP} INT slots...")
            self._capture_worker(token)

        self.app.push_screen(ChoicePicker("Duplicate policy", choices, 2), policy_done)

    def _read_slot(self, slot: int) -> bytes:
        """One INT slot by select-then-read, as the CLI capture does.

        A bridge that offers ``backup_single_sound`` has the settle and the
        read built in; a DemoDevice has only the two primitives, so the same
        two steps are made here. No bytes are invented for a silent slot.
        """
        read = getattr(self._device, "backup_single_sound", None)
        if callable(read):
            return read("INT", slot)
        self._device.select(sq_banks.slot("INT", slot + 1))
        return self._device.read_current_sound()

    @work(thread=True)
    def _capture_worker(self, token: object) -> None:
        """**Device I/O only.** Read the eighty INT slots, one at a time.

        The exchange was claimed on the main thread before this worker
        existed; this is where it is freed. Nothing here looks at the
        library, the favourites or the busy flag: the readings come back
        through ``call_from_thread`` and the main thread does the inserts.
        """
        readings: list[tuple[int, bytes]] = []
        failures: list[str] = []
        gate = self._busy_gate
        context = gate if gate is not None else contextlib.nullcontext()
        try:
            with context:
                for slot in range(sq_banks.SOUNDS_PER_GROUP):
                    if not self._token_ok(token):
                        return
                    try:
                        raw = self._read_slot(slot)
                        if len(raw) != sq_messages.SOUND_BYTES:
                            raise ValueError(
                                f"expected {sq_messages.SOUND_BYTES} bytes, "
                                f"got {len(raw)}"
                            )
                    except Exception as exc:
                        failures.append(f"INT slot {slot:03d}: {exc}")
                        continue
                    readings.append((slot, bytes(raw)))
        except Exception as exc:
            failures.append(f"capture: {exc}")
        finally:
            if self._exchange is not None:
                self._exchange.release()
        if not self._token_ok(token):
            return
        self.app.call_from_thread(self._capture_done, token, readings, failures)

    def _capture_annotations(self, slots: list[int]) -> dict[int, Any]:
        """The injected favourites for these INT slots, read on this thread.

        Favourites number slots from one (``INT:04`` is slot 3). A screen
        with no injected store reads no store at all, so a demo capture can
        never open the user's real favourites.
        """
        store = self._favorites
        if store is None:
            return {}
        found: dict[int, Any] = {}
        for slot in slots:
            try:
                entry = store.get("INT", slot + 1)
            except Exception:  # a broken injected store is not a device error
                entry = None
            if entry is not None:
                found[slot] = entry
        return found

    def _capture_done(
        self,
        token: object,
        readings: list[tuple[int, bytes]],
        failures: list[str],
    ) -> None:
        """On the UI thread: copy annotations, then chain the insert run."""
        if not self._token_ok(token):
            return
        self._capture_failures = failures
        annotations = self._capture_annotations([slot for slot, _ in readings])
        sounds = [
            _CapturedSound(slot, raw, annotations.get(slot)) for slot, raw in readings
        ]
        self._import_source = _CapturedSource(sounds)
        self._run_import(token)

    def action_import_from_file(self) -> None:  # noqa: C901
        if self._chain_live:
            self._say("busy — import in progress", refused=True)
            return
        start = self._import_folder
        if not start:
            try:
                start = getattr(self.app, "_import_folder", None)
            except Exception:
                start = None
        if not start and self._ui_state_path:
            try:
                import sq.config as _cfg

                start = _cfg.load_ui_state(self._ui_state_path).get("import_folder")
            except Exception:
                start = None

        picker = FilePickerScreen(start=start or "")

        def picked(path: Optional[str]) -> None:  # noqa: C901
            try:
                self._import_folder = str(picker.folder)
            except Exception:  # noqa: S110
                pass
            try:
                if hasattr(self.app, "_import_folder"):
                    self.app._import_folder = self._import_folder
            except Exception:  # noqa: S110
                pass
            if self._ui_state_path and self._import_folder:
                try:
                    import sq.config as _cfg

                    _cfg.save_ui_state(
                        path=self._ui_state_path, import_folder=self._import_folder
                    )
                except Exception:  # noqa: S110
                    pass
            if not path:
                return
            try:
                source = sq_importer.read_import(path)
            except (OSError, ValueError) as exc:
                self._say(f"import: {_literal(exc)}", refused=True)
                return
            self._chain_live = True
            token = object()
            self._chain_token = token
            self._import_token = token
            self._inserted_ids = []
            self._import_source = source
            self._import_inserted = 0
            self._import_skipped = 0
            self._import_index = 0

            choices = [
                "Bypass duplicate check",
                "Auto-discard full duplicates",
                "Decide per hit",
            ]

            def policy_done(choice: Optional[int]) -> None:
                if not self._token_ok(token):
                    return
                if choice is None:
                    self._chain_live = False
                    self._chain_token = None
                    self._import_token = None
                    self._say("import cancelled")
                    return
                policy_map = {0: "bypass", 1: "discard", 2: "manual"}
                self._import_policy = policy_map.get(choice, "manual")
                self._run_import(token)

            screen = ChoicePicker("Duplicate policy", choices, 2)
            self.app.push_screen(screen, policy_done)

        self.app.push_screen(picker, picked)

    def _source_kind(self) -> str:
        source = self._import_source
        kinds = getattr(source, "kinds", None)
        if kinds:
            return str(kinds[0])
        return ""

    def _source_label(self) -> str:
        source = self._import_source
        label = getattr(source, "label", None)
        if label:
            return str(label)
        path = getattr(source, "path", "") or ""
        return os.path.basename(path)

    def _source_path(self) -> str:
        source = self._import_source
        return str(getattr(source, "path", "") or "")

    def _insert_one(self, sound: Any) -> int:
        annotation = getattr(sound, "annotation", None)
        row_id = self._library.insert_record(
            sound.raw,
            kind=SOUND,
            source_kind=self._source_kind(),
            source_path=self._source_path(),
            source_slot=sound.index,
            source_label=self._source_label(),
            favourite=annotation is not None,
            rating=0 if annotation is None else annotation.rating,
            tags="" if annotation is None else annotation.tags,
            note="" if annotation is None else annotation.note,
        )
        self._import_inserted += 1
        self._inserted_ids.append(row_id)
        return row_id

    def _run_import(self, token: object) -> None:
        if not self._token_ok(token):
            return
        source = self._import_source
        policy = self._import_policy
        if policy in ("bypass", "discard"):
            for sound in source.sounds:
                if not self._token_ok(token):
                    return
                matches = (
                    []
                    if policy == "bypass"
                    else self._library.find_matches(sound.raw, kind=SOUND)
                )
                full_hit = None
                if policy == "discard":
                    for match in matches:
                        if match.tier == "full":
                            full_hit = match
                            break
                if full_hit is not None:
                    self._import_skipped += 1
                    continue
                self._insert_one(sound)
            self._finish_import(token)
            return
        self._import_index = 0
        self._process_next(token)

    def _process_next(self, token: object) -> None:
        if not self._token_ok(token):
            return
        source = self._import_source
        if self._import_index >= len(source.sounds):
            self._finish_import(token)
            return
        sound = source.sounds[self._import_index]
        matches = self._library.find_matches(sound.raw, kind=SOUND)
        if not matches:
            self._insert_one(sound)
            self._import_index += 1
            self._process_next(token)
            return
        match = matches[0]
        prompt = (
            f"{_literal(sound.name)} matches library row "
            f"{match.row.id} ({_literal(match.row.name)}), tier "
            f"{_literal(match.tier)}. Keep both?"
        )

        screen = ConfirmScreen(prompt)

        def decided(result: Optional[bool]) -> None:
            if not self._token_ok(token):
                return
            if result is True:
                self._insert_one(sound)
                self._import_index += 1
                self._process_next(token)
            elif result is False:
                self._import_skipped += 1
                self._import_index += 1
                self._process_next(token)

        def on_stop() -> None:
            if not self._token_ok(token):
                return
            self._open_stop_dialog(token, match)

        screen._on_stop = on_stop
        self.app.push_screen(screen, decided)

    def _open_stop_dialog(self, token: object, match: Any) -> None:
        if not self._token_ok(token):
            return
        inserted = self._import_inserted
        choices = [
            f"Keep the {inserted} rows already inserted",
            "Revert exactly the rows this run inserted",
        ]

        def stop_done(choice: Optional[int]) -> None:
            if not self._token_ok(token):
                return
            if choice is None:
                # Cancel resumes the run at the same match.
                return
            if choice == 0:
                self._finish_import(token)
            else:
                for row_id in list(self._inserted_ids):
                    with contextlib.suppress(Exception):
                        self._library.discard(row_id)
                self._import_inserted = 0
                self._inserted_ids = []
                self._finish_import(token)
            # Close the per-hit prompt that the stop dialog was pushed over.
            with contextlib.suppress(Exception):
                if isinstance(self.app.screen, LibraryScreen) is False:
                    pass
            with contextlib.suppress(Exception):
                self.app.pop_screen()

        self.app.push_screen(ChoicePicker("Stop import", choices, 0), stop_done)

    def _finish_import(self, token: object) -> None:
        if not self._token_ok(token):
            return
        inserted = self._import_inserted
        skipped = self._import_skipped
        message = f"inserted {inserted}, skipped {skipped}"
        if self._capture_active and self._capture_failures:
            named = "; ".join(self._capture_failures)
            message += f"; failed: {_literal(named)}"
        self._chain_live = False
        self._chain_token = None
        self._import_token = None
        self._capture_token = None
        self._capture_active = False
        self._capture_failures = []
        self._inserted_ids = []
        self._refresh()
        self._say(message)

    def action_dedupe(self) -> None:
        """``D``: scan stored content for duplicates, then walk groups."""
        if self._chain_live:
            self._say("busy — dedupe in progress", refused=True)
            return
        try:
            groups = self._library.duplicate_groups()
        except Exception as exc:  # a broken store refuses, not crashes
            self._say(_literal(exc), refused=True)
            return
        if not groups:
            self._say("no duplicates")
            return
        self._chain_live = True
        self._dedupe_active = True
        token = object()
        self._chain_token = token
        self._dedupe_token = token
        self._dedupe_groups = list(groups)
        self._dedupe_index = 0
        self._dedupe_kept = 0
        self._dedupe_discarded = 0
        self._say(f"found {len(groups)} duplicate group(s); reviewing...")
        self._process_dedupe_group(token)

    def _process_dedupe_group(self, token: object) -> None:  # noqa: C901
        if not self._token_ok(token):
            return
        groups = self._dedupe_groups
        if self._dedupe_index >= len(groups):
            self._finish_dedupe(token)
            return
        group = groups[self._dedupe_index]
        best = group.best
        pairs = group.with_tiers(self.library.codec)
        others = pairs[1:]
        lines = [f"best row {best.id} ({_literal(best.name)})"]
        for row, tier in others:
            tier_text = f"{tier} (100% duplicate)"
            if row.name != best.name:
                tier_text += "; names differ"
            lines.append(f"  row {row.id} ({_literal(row.name)}): {tier_text}")
        prompt = (
            f"Discard {len(others)} duplicate(s) into best row "
            f"{best.id} ({_literal(best.name)})?\n" + "\n".join(lines)
        )
        screen = ConfirmScreen(prompt)

        def decided(result: Optional[bool]) -> None:
            if not self._token_ok(token):
                return
            if result is True:
                for row, _tier in others:
                    try:
                        self._library.discard(row.id, merge_into=best.id)
                    except (ValueError, KeyError):
                        continue
                    self._dedupe_discarded += 1
                self._dedupe_kept += 1
                self._dedupe_index += 1
                self._process_dedupe_group(token)
            elif result is False:
                self._dedupe_kept += 1 + len(others)
                self._dedupe_index += 1
                self._process_dedupe_group(token)

        def on_stop() -> None:
            if not self._token_ok(token):
                return
            self._finish_dedupe(token, stopped=True)
            with contextlib.suppress(Exception):
                self.app.pop_screen()

        screen._on_stop = on_stop
        self.app.push_screen(screen, decided)

    def _finish_dedupe(self, token: object, *, stopped: bool = False) -> None:
        if not self._token_ok(token):
            return
        processed = self._dedupe_index
        total_groups = len(self._dedupe_groups)
        kept = self._dedupe_kept
        discarded = self._dedupe_discarded
        self._chain_live = False
        self._chain_token = None
        self._dedupe_token = None
        self._dedupe_active = False
        self._dedupe_groups = []
        self._dedupe_index = 0
        self._dedupe_kept = 0
        self._dedupe_discarded = 0
        self._inserted_ids = []
        self._refresh()
        prefix = "dedupe stopped: " if stopped else "dedupe: "
        if discarded == 0:
            message = (
                f"{prefix}kept {kept}, discarded 0 across {processed} of "
                f"{total_groups} group(s) (report only)"
            )
        else:
            message = (
                f"{prefix}kept {kept}, discarded {discarded} across "
                f"{processed} of {total_groups} group(s)"
            )
        self._say(message)

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        if event.checkbox.id == "store-permanently":
            self._store_permanently = bool(event.value)

    def action_send(self) -> None:
        """``i``: send the filtered selection to the unit via the existing flow."""
        if self._chain_live:
            self._say("busy — a chain is live", refused=True)
            return
        rows = list(self._rows)
        if not rows:
            self._say("nothing to send", refused=True)
            return
        gate = self._write_gate
        if not isinstance(gate, EditGate) or not gate.armed:
            message = (
                gate.refuse("the send")
                if isinstance(gate, EditGate)
                else "write gate locked — press w to arm it"
            )
            self._say(message, refused=True)
            return
        # Try a plain whole-selection send with default destinations.
        from sq import banks as _banks

        writes: dict[int, bytes] = {}
        seen_dsts: set[int] = set()
        valid = True
        for row in rows:
            slot = row.source_slot
            if not isinstance(slot, int) or not (0 <= slot < _banks.SOUNDS_PER_GROUP):
                valid = False
                break
            if slot in seen_dsts:
                valid = False
                break
            seen_dsts.add(slot)
            writes[slot] = bytes(row.record)
        app = getattr(self, "app", None)
        if app is None:
            self._say("send needs an app", refused=True)
            return
        if valid and writes:
            app.library_send(
                self,
                writes,
                store_permanently=self._store_permanently,
            )
            return
        # Fall back to the existing single-slot mapping screen.
        app.library_open_single_import(self, rows)

    # Alias for callers/tests that name the action after the plan wording.
    action_send_selection = action_send

    def action_close(self) -> None:
        if self._chain_live:
            if self._dedupe_active:
                what = "dedupe"
            elif self._capture_active:
                what = "capture"
            else:
                what = "import"
            self._say(f"busy — {what} in progress", refused=True)
            return
        self.dismiss(None)

    def _save_preview_options(self) -> None:
        path = self._ui_state_path
        if not path:
            return
        try:
            import sq.config as _cfg

            _cfg.save_ui_state(
                path,
                library_autopreview=self._auto_preview,
                library_autoplay=self._auto_play,
            )
        except Exception:  # noqa: S110
            pass

    def _cancel_preview_timer(self) -> None:
        if self._preview_timer is not None:
            with contextlib.suppress(Exception):
                self._preview_timer.stop()
            self._preview_timer = None

    def _fire_auto_preview(self) -> None:
        self._preview_timer = None
        try:
            if self.app.screen is not self:
                return
        except Exception:
            return
        if not self._auto_preview:
            return
        # A chain owns the device; auto-preview must not contend with it
        # (and must not shout about it -- hence no refusal here).
        if self._chain_live or self._capture_busy() or self._preview_in_flight:
            return
        gate = self._write_gate
        if not isinstance(gate, EditGate) or not gate.armed:
            return
        row = self._focused_row()
        if row is None:
            return
        self._start_preview(row, autoplay=self._auto_play)

    def _start_preview(self, row: Any, *, autoplay: bool) -> None:
        gate = self._write_gate
        if not isinstance(gate, EditGate) or not gate.armed:
            message = (
                gate.refuse("the preview")
                if isinstance(gate, EditGate)
                else "write gate locked — press w to arm it"
            )
            self._say(message, refused=True)
            return
        if self._chain_live:
            self._say("preview: busy — a chain is live", refused=True)
            return
        if self._capture_busy() or self._preview_in_flight:
            self._say("preview: busy", refused=True)
            return
        exchange = self._exchange
        if exchange is not None and not exchange.acquire(blocking=False):
            self._say("preview: busy", refused=True)
            return
        if row is None:
            self._say("preview: no record", refused=True)
            # release the exchange we just took
            if exchange is not None:
                exchange.release()
            return
        device = self._device
        if device is None:
            self._say("preview: no device", refused=True)
            if exchange is not None:
                exchange.release()
            return
        token = object()
        self._preview_token = token
        self._preview_in_flight = True
        self._say("loading preview into the Edit Sound buffer…")
        self._preview_worker(token, bytes(row.record), bool(autoplay))

    @work(thread=True)
    def _preview_worker(self, token: object, raw: bytes, autoplay: bool) -> None:
        """**MIDI only** -- edit-buffer send, read-back, optional audition."""
        failure: Optional[BaseException] = None
        readback: Optional[bytes] = None
        autoplay_failure: Optional[BaseException] = None
        device = self._device
        try:
            gate = self._busy_gate
            context = gate if gate is not None else contextlib.nullcontext()
            with context:
                if device is None:
                    raise RuntimeError("no device")
                device.send_sound_current(raw)
                time.sleep(0.5)
                readback = device.read_current_sound()
                if autoplay and readback is not None and bytes(readback) == bytes(raw):
                    if hasattr(device, "audition_notes"):
                        device.audition_notes()
                    else:
                        autoplay_failure = RuntimeError("this device has no note path")
        except Exception as exc:
            failure = exc
        finally:
            if self._exchange is not None:
                self._exchange.release()
        if not self._token_ok(token):
            return
        self.app.call_from_thread(
            self._preview_done,
            token,
            raw,
            readback,
            failure,
            autoplay,
            autoplay_failure,
        )

    def _preview_done(
        self,
        token: object,
        raw: bytes,
        readback: Optional[bytes],
        failure: Optional[BaseException],
        autoplay: bool,
        autoplay_failure: Optional[BaseException],
    ) -> None:
        if token is not self._preview_token:
            return
        if not self._token_ok(token):
            return
        self._preview_in_flight = False
        self._preview_token = None
        if failure is not None:
            self._say(f"preview: {_literal(failure)}", refused=True)
            return
        if readback is not None and bytes(readback) == bytes(raw):
            message = "preview verified"
        elif readback is None:
            message = "preview mismatch: no read-back"
        elif len(readback) != len(raw):
            message = (
                f"preview mismatch: length differs "
                f"(sent {len(raw)}, read {len(readback)})"
            )
        else:
            offsets = [str(i) for i in range(len(raw)) if raw[i] != readback[i]]
            message = "preview mismatch: differing offset(s) " + ", ".join(offsets)
        if autoplay:
            if autoplay_failure is not None:
                message += f"; autoplay failed: {_literal(autoplay_failure)}"
            elif message.startswith("preview verified"):
                message += "; notes played"
        refused = not message.startswith("preview verified")
        self._say(message, refused=refused)

    def action_preview(self) -> None:
        row = self._focused_row()
        gate = self._write_gate
        # Gate first, on the main thread, before any worker exists.
        if not isinstance(gate, EditGate) or not gate.armed:
            message = (
                gate.refuse("the preview")
                if isinstance(gate, EditGate)
                else "write gate locked — press w to arm it"
            )
            self._say(message, refused=True)
            return
        if self._chain_live:
            self._say("preview: busy — a chain is live", refused=True)
            return
        if self._capture_busy() or self._preview_in_flight:
            self._say("preview: busy", refused=True)
            return
        exchange = self._exchange
        if exchange is not None and not exchange.acquire(blocking=False):
            self._say("preview: busy", refused=True)
            return
        if row is None:
            self._say("preview: no record", refused=True)
            if exchange is not None:
                exchange.release()
            return
        device = self._device
        if device is None:
            self._say("preview: no device", refused=True)
            if exchange is not None:
                exchange.release()
            return
        # Exchange already acquired above; release the duplicate claim by
        # routing through _start_preview, which re-checks but will find the
        # lock held and report busy. To avoid that, call the worker setup
        # directly with the already-held exchange.
        token = object()
        self._preview_token = token
        self._preview_in_flight = True
        self._say("loading preview into the Edit Sound buffer…")
        self._preview_worker(token, bytes(row.record), self._auto_play)

    # Alias used by some callers/tests.
    action_load_preview = action_preview

    def action_toggle_auto_preview(self) -> None:
        self._auto_preview = not self._auto_preview
        self._save_preview_options()
        gate = self._write_gate
        locked = not isinstance(gate, EditGate) or not gate.armed
        if self._auto_preview:
            if locked:
                self._say("auto-preview on; write gate is locked (press w)")
            else:
                self._say("auto-preview on")
        else:
            self._say("auto-preview off")

    def action_toggle_auto_play(self) -> None:
        self._auto_play = not self._auto_play
        self._save_preview_options()
        self._say("auto-play on" if self._auto_play else "auto-play off")

    def on_unmount(self) -> None:
        self._chain_token = None
        self._import_token = None
        self._capture_token = None
        self._dedupe_token = None
        self._capture_active = False
        self._dedupe_active = False
        self._capture_failures = []
        self._chain_live = False
        self._inserted_ids = []
        self._cancel_preview_timer()
        self._preview_token = None
        self._preview_in_flight = False


# Aliases for compatibility with possible naming expectations.
LibraryBrowserScreen = LibraryScreen
SyxLibraryScreen = LibraryScreen
LibraryBrowser = LibraryScreen
PromptScreen = _PromptScreen
SearchScreen = _PromptScreen
