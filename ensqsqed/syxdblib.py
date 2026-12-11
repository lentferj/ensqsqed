# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# ensqsqed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.

"""The device adapters the shared library screen hands its work to.

The library's browser (:mod:`vinsynlib.ui.library`) owns the flow and knows
nothing about MIDI; this module is the project's half of that bargain. Each
adapter implements one of the library's protocols over machinery that
already exists -- the bridge's reads and loads, the write loop's backup and
read-back verify, the demo's structural clone of both -- so every hardware
fact stays in :mod:`ensqsqed` and exactly one copy of it exists. The
library sees only the protocol shapes.

The adapters are synchronous where the protocols are: the shared screen
reads on the main thread and has no worker, so :meth:`EnsCaptureSource.items`
runs the whole sweep in the caller's thread and
:meth:`EnsPreviewer.preview` returns its verdict as a value rather than
through a callback. What the local browser used to do in a worker thread
the caller now simply waits for; that is the library screen's architecture,
not a change to the device exchange itself -- the same lock is claimed and
released around the same bytes.

Sending stays a hand-off, not a second writer. The bank the library built
is converted to the app's existing send hand-off, so the existing gates,
two confirmations, import worker, read-back verify and undo entry remain
the only writer. The edit-buffer versus permanent-store choice that used
to live on the local screen's checkbox moves into this adapter's own mode
question, preserving the behaviour rather than the widget.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable, Sequence
from typing import Any

from sq import banks, messages
from vinsynlib.ui.library import (
    PREVIEW_FAILED,
    PREVIEW_MISMATCH,
    PREVIEW_REFUSED,
    PREVIEW_VERIFIED,
    CaptureItem,
    PreviewResult,
    SourceBank,
)

#: How a send asks which kind of import this is. The adapter is UI-free,
#: so the question itself is a seam: the app wires it to the same choice
#: screen the local browser pushed, and a test answers directly.
ModeAsker = Callable[[Sequence[str], Callable[[int | None], None]], None]

_SOUND = "sound"
_SOUNDS_PER_GROUP = banks.SOUNDS_PER_GROUP
_SOUND_BYTES = messages.SOUND_BYTES


__all__ = ["EnsCaptureSource", "EnsPreviewer", "EnsSender"]


class EnsCaptureSource:
    """The library's ``CaptureSource`` over the INT select-then-read sweep.

    ``items()`` is the whole sweep, synchronous in the caller's thread:
    the exchange is claimed before the first request and released after
    the last, exactly as the local worker claimed and released it. A slot
    that does not answer is named in :attr:`failures` and the sweep moves
    on -- the other slots are independent -- so a partial capture still
    reaches the library's insert chain.

    Each item carries the slot's favourite annotations, resolved from the
    app's favourites store -- the ``favorites=`` seam -- at capture time
    with the same lookup the local browser made after its worker came
    home: the entry at bank ``"INT"``, or the no-annotation defaults for
    a slot with none. The adapter runs on the main thread, so the store
    is read synchronously, exactly where the local screen read it.
    """

    def __init__(
        self,
        device: Any,
        *,
        exchange: Any,
        busy_gate: Any,
        is_busy: Callable[[], bool] | None = None,
        favorites: Any = None,
    ) -> None:
        self._device = device
        self._exchange = exchange
        self._busy_gate = busy_gate
        self._is_busy = is_busy
        self._favorites = favorites
        #: Why each unread slot is missing, as ``(slot, sentence)`` pairs,
        #: from the most recent sweep. The shared screen reads this
        #: attribute after ``items()`` and copies the sentences verbatim
        #: into the capture report.
        self.failures: list[tuple[int, str]] = []

    def label(self) -> str:
        """Where a captured row came from, as the store records it."""
        return "device"

    def _favourite_entry(self, slot: int) -> Any:
        """The slot's current favourites entry, or ``None``.

        The same lookup the local browser made after its capture worker
        came home: the entry at bank ``"INT"``, or ``None`` when the app
        handed in no store or the slot holds no favourite. Synchronous,
        because the adapter runs on the main thread.
        """
        if self._favorites is None:
            return None
        try:
            return self._favorites.get("INT", slot + 1)
        except Exception:  # a broken injected store is not a device error
            return None

    def _read_slot(self, slot: int) -> bytes:
        """One INT slot by select-then-read, as the CLI capture does.

        A bridge that offers ``backup_single_sound`` has the settle and the
        read built in; a DemoDevice has only the two primitives, so the same
        two steps are made here. No bytes are invented for a silent slot.
        """
        read = getattr(self._device, "backup_single_sound", None)
        if callable(read):
            return read("INT", slot)
        self._device.select(banks.slot("INT", slot + 1))
        return self._device.read_current_sound()

    def _device_busy(self) -> bool:
        """The app's one-session rule, from the seams the app handed in."""
        gate_busy = self._busy_gate is not None and (
            self._busy_gate.check() is not None or self._busy_gate.is_busy()
        )
        return (
            gate_busy
            or (self._is_busy is not None and bool(self._is_busy()))
            or (self._exchange is not None and self._exchange.locked())
        )

    def items(self) -> list[CaptureItem]:
        """Sweep the INT bank and return one :class:`CaptureItem` per slot.

        Busy -- the app's one-session rule -- and a missing device are
        ``ValueError``\\s, which is what the library's capture action
        catches and renders. A failure of the exchange itself (as opposed
        to one silent slot) ends the sweep the same way, rather than
        escaping as a bare exception the shared screen would not catch.
        """
        # Reset before any refusal can return: the screen reads ``failures``
        # after a successful sweep only, but a caller inspecting a refused
        # one must see this sweep's emptiness, not the previous sweep's
        # unread slots.
        self.failures = []
        if self._device is None:
            raise ValueError("no device connection for capture")
        if self._device_busy() or not self._exchange.acquire(blocking=False):
            raise ValueError("busy -- device capture not started")
        collected: list[CaptureItem] = []
        gate = self._busy_gate
        context = gate if gate is not None else contextlib.nullcontext()
        try:
            with context:
                for slot in range(_SOUNDS_PER_GROUP):
                    try:
                        raw = self._read_slot(slot)
                        if len(raw) != _SOUND_BYTES:
                            raise ValueError(
                                f"expected {_SOUND_BYTES} bytes, got {len(raw)}"
                            )
                    except Exception as exc:
                        self.failures.append((slot, f"INT slot {slot:03d}: {exc}"))
                        continue
                    entry = self._favourite_entry(slot)
                    collected.append(
                        CaptureItem(
                            slot=slot,
                            name=messages.sound_name(raw).rstrip(),
                            record=bytes(raw),
                            kind=_SOUND,
                            favourite=entry is not None,
                            rating=0 if entry is None else entry.rating,
                            tags="" if entry is None else entry.tags,
                            note="" if entry is None else entry.note,
                        )
                    )
        except Exception as exc:
            raise ValueError(f"the capture sweep failed: {exc}") from exc
        finally:
            self._exchange.release()
        return collected


class EnsSender:
    """The library's ``Sender`` over the app's own send flow.

    The library hands over a frozen bank and asks for nothing in return;
    what happens next is the whole project write path -- plan, confirm,
    backup, store, read-back verify, undo entry -- and it already exists
    in the import screens and the app's ``library_send`` hand-off. This
    adapter therefore converts and routes; it writes nothing itself. It
    does check the app's write gate before asking the mode question, and
    refuses a locked one, so the user is not walked through a choice that
    cannot be sent; the screens it then hands the bank to re-check the
    gate themselves, because every import does.

    The edit-buffer versus permanent-store choice that used to live on the
    local screen's checkbox moves into this adapter's own mode question,
    with the two labels the local screen's checkbox implied. A locked
    gate and a bank the unit cannot take are ``ValueError``\\s naming the
    reason, so the shared screen renders them as the send result.
    """

    def __init__(
        self,
        app: Any,
        *,
        screen: Any = None,
        ask_mode: ModeAsker | None = None,
    ) -> None:
        self._app = app
        # ``None`` means "resolve from the app at call time" so the
        # sender can be built before the screen exists. A value handed in
        # (including by tests) is used verbatim.
        self._screen = screen
        self._ask_mode = ask_mode

    @property
    def screen(self) -> Any:
        """The screen this sender hands banks to.

        Resolves to the injected screen when one was given, otherwise to
        ``app.screen`` at call time, so construction order no longer
        matters and tests can still inject one.
        """
        if self._screen is not None:
            return self._screen
        app = self._app
        if app is None:
            return None
        return getattr(app, "screen", None)

    def _default_ask_mode(self) -> ModeAsker | None:
        app = self._app
        if app is None or not hasattr(app, "push_screen"):
            return None

        def ask(choices: Sequence[str], answered: Callable[[int | None], None]) -> None:
            from ensqsqed.choices import ChoicePicker

            def done(index: int | None) -> None:
                answered(index)

            try:
                app.push_screen(ChoicePicker("Send", list(choices), 0), done)
            except Exception:
                answered(None)

        return ask

    def send(self, bank: SourceBank) -> None:  # noqa: C901
        """Convert the library's bank and hand it to the chosen mode."""
        if self._app is None:
            raise ValueError("send is not wired: no app")
        screen = self.screen
        if screen is None:
            raise ValueError("send is not wired: no screen")
        app = self._app
        gate = getattr(app, "_gate", None)
        if callable(gate):
            gate = gate()
        if gate is not None and not getattr(gate, "armed", True):
            refusal = getattr(gate, "refuse", None)
            if callable(refusal):
                raise ValueError(str(refusal("the send")))
            raise ValueError("the write gate is locked; press w to arm it")
        if not bank.rows:
            raise ValueError("the selection is empty: holds no sounds; nothing sent")
        kinds = {row.kind for row in bank.rows}
        if len(kinds) > 1:
            named = ", ".join(sorted(kinds))
            raise ValueError(
                f"send writes sounds only; the selection holds more than one "
                f"kind: {named}"
            )
        if kinds != {_SOUND}:
            named = ", ".join(sorted(kinds))
            raise ValueError(f"send writes sounds only; the selection holds: {named}")
        for row in bank.rows:
            if len(row.record) != _SOUND_BYTES:
                raise ValueError(
                    f"record width is wrong: expected {_SOUND_BYTES} bytes, "
                    f"got {len(row.record)}"
                )
        device = getattr(app, "device", None)
        if not (device is not None and hasattr(device, "send_sound_slots")):
            raise ValueError("send not sent: this device has no sound-write path")

        ask_mode = self._ask_mode
        if ask_mode is None:
            ask_mode = self._default_ask_mode()
        if ask_mode is None:
            raise ValueError("send is not wired: EnsSender needs an ask_mode seam")

        # Destination: the row's stored source slot when every row has one
        # that is valid and unique -- exactly what the local whole-selection
        # send built. Otherwise the single-mapping screen takes over.
        writes: dict[int, bytes] = {}
        seen_dsts: set[int] = set()
        valid = True
        for row in bank.rows:
            slot = row.slot
            if not isinstance(slot, int) or not (0 <= slot < _SOUNDS_PER_GROUP):
                valid = False
                break
            if slot in seen_dsts:
                valid = False
                break
            seen_dsts.add(slot)
            writes[slot] = bytes(row.record)

        choices = ["Send to the edit buffer", "Send and store permanently"]

        def answered(index: int | None) -> None:
            if index is None:
                return
            store_permanently = bool(index == 1)
            if valid and writes:
                app.library_send(
                    screen,
                    writes,
                    store_permanently=store_permanently,
                )
                return
            app.library_open_single_import(
                screen,
                list(bank.rows),
                store_permanently=store_permanently,
            )

        ask_mode(choices, answered)


class EnsPreviewer:
    """The library's ``Previewer`` over the edit buffer and the audition.

    A preview loads the record into the edit buffer -- never a store --
    reads it back and classifies the difference the way the local browser
    did: byte-for-byte agreement is :data:`PREVIEW_VERIFIED`, any
    difference is :data:`PREVIEW_MISMATCH` with the differing offsets
    named, and an exchange that fails before a verdict is
    :data:`PREVIEW_FAILED`. The write gate is checked here, before
    anything is sent, and a locked gate is :data:`PREVIEW_REFUSED`.

    The audition is the device's own: its ``audition_notes`` sends the
    note-offs and the CC 123 all-notes-off in a ``finally``, so a
    mid-phrase failure cannot leave a note hanging. This adapter only
    decides whether to audition -- the ``autoplay`` seam, read at call
    time -- and reports honestly in ``played`` whether it happened: a
    failed audition is not a successful one, and its reason rides
    ``detail`` without changing the load verdict.
    """

    def __init__(
        self,
        device: Any,
        *,
        exchange: Any,
        busy_gate: Any,
        write_gate: Any = None,
        is_busy: Callable[[], bool] | None = None,
        autoplay: Callable[[], bool] | None = None,
    ) -> None:
        self._device = device
        self._exchange = exchange
        self._busy_gate = busy_gate
        self._write_gate = write_gate
        self._is_busy = is_busy
        self._autoplay = autoplay

    def _gate_refusal(self) -> str | None:
        """The gate's own sentence, or the locked one when no gate arrived."""
        gate = self._write_gate
        if gate is None:
            return "write gate is locked (press w)"
        check = getattr(gate, "check", None)
        if callable(check):
            reason = check()
            if reason:
                return str(reason)
        armed = getattr(gate, "armed", None)
        if armed is not None and not armed:
            refuse = getattr(gate, "refuse", None)
            if callable(refuse):
                return str(refuse("the preview"))
            return "write gate locked — press w to arm it"
        return None

    def _device_busy(self) -> bool:
        """The app's one-session rule, from the seams the app handed in."""
        gate_busy = self._busy_gate is not None and (
            self._busy_gate.check() is not None or self._busy_gate.is_busy()
        )
        return (
            gate_busy
            or (self._is_busy is not None and bool(self._is_busy()))
            or (self._exchange is not None and self._exchange.locked())
        )

    def preview(self, record: bytes, kind: str) -> PreviewResult:
        """Load, read back, classify, and audition when armed."""
        record = bytes(record)
        refusal = self._gate_refusal()
        if refusal is not None:
            return PreviewResult(PREVIEW_REFUSED, refusal)
        if kind != _SOUND:
            return PreviewResult(
                PREVIEW_REFUSED, f"the edit buffer loads sounds only, not {kind}"
            )
        if self._device is None:
            return PreviewResult(PREVIEW_REFUSED, "no device")
        if self._device_busy() or not self._exchange.acquire(blocking=False):
            return PreviewResult(PREVIEW_REFUSED, "busy")
        gate = self._busy_gate
        context = gate if gate is not None else contextlib.nullcontext()
        try:
            with context:
                return self._load_and_classify(record)
        except Exception as exc:
            return PreviewResult(PREVIEW_FAILED, str(exc))
        finally:
            self._exchange.release()

    def _load_and_classify(self, record: bytes) -> PreviewResult:
        """The load, the read-back and the verdict, inside the busy gate."""
        device = self._device
        device.send_sound_current(record)
        time.sleep(0.5)
        readback = device.read_current_sound()
        if readback is None:
            verdict = PreviewResult(PREVIEW_MISMATCH, "no read-back")
        elif bytes(readback) == bytes(record):
            verdict = PreviewResult(PREVIEW_VERIFIED)
        elif len(readback) != len(record):
            verdict = PreviewResult(
                PREVIEW_MISMATCH,
                f"length differs (sent {len(record)}, read {len(readback)})",
            )
        else:
            offsets = [str(i) for i in range(len(record)) if record[i] != readback[i]]
            verdict = PreviewResult(
                PREVIEW_MISMATCH, f"differing offset(s) {', '.join(offsets)}"
            )
        if verdict.outcome != PREVIEW_VERIFIED:
            return verdict
        if self._autoplay is None or not self._autoplay():
            return verdict
        try:
            device.audition_notes()
        except Exception as exc:
            note = f"audition failed: {exc}"
            detail = f"{verdict.detail}; {note}" if verdict.detail else note
            return PreviewResult(verdict.outcome, detail, False)
        return PreviewResult(verdict.outcome, verdict.detail, True)
