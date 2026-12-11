# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.

"""EnsSender: the library's bank converted and routed into the send flow."""

from __future__ import annotations

from typing import Any

import pytest

from ensqsqed.demo import DemoDevice
from ensqsqed.gate import EditGate
from ensqsqed.syxdblib import EnsSender
from sq import banks, messages
from vinsynlib.ui.library import (
    CaptureSource,
    Previewer,
    Sender,
    SourceBank,
    SourceRow,
)

_DEMO = DemoDevice()


def _sound(slot: int) -> bytes:
    return _DEMO._banks["INT"][slot]


class AskMode:
    def __init__(self, index: int | None):
        self.index = index
        self.asked: list[list[str]] = []

    def __call__(self, choices: Any, answered: Any) -> None:
        self.asked.append(list(choices))
        answered(self.index)


class Hand:
    def __init__(self):
        self.handed: list[Any] = []

    def __call__(self, payload: Any) -> None:
        self.handed.append(payload)


class FakeApp:
    def __init__(self, *, armed=True, device=None, has_send=True):
        self._write_gate = EditGate(armed=armed)
        if device is not None:
            self.device = device
        elif not has_send:
            self.device = type("NoSendDevice", (), {})()
        else:
            self.device = DemoDevice()
        self.library_send_calls = []
        self.single_import_calls = []

    @property
    def _gate(self):
        return self._write_gate

    def library_send(self, screen, writes, *, store_permanently=False):
        self.library_send_calls.append((screen, dict(writes), store_permanently))

    def library_open_single_import(self, screen, records, *, store_permanently=False):
        self.single_import_calls.append((screen, list(records), store_permanently))


def make_sender(
    *, index: int | None = 0, app=None, screen="SCREEN", ask_mode=None, **kw
):
    if app is None:
        app = FakeApp(**kw)
    if ask_mode is None:
        ask_mode = AskMode(index)
    return EnsSender(app, screen=screen, ask_mode=ask_mode), app, ask_mode


def _bank(*rows: SourceRow, **kwargs: Any) -> SourceBank:
    return SourceBank(
        label=kwargs.pop("label", "library selection"),
        rows=rows,
        library_selection=kwargs.pop("library_selection", True),
    )


def test_mode_question_labels():
    sender, app, ask = make_sender(index=None)  # noqa: RUF059
    sender.send(_bank(SourceRow("One", _sound(0), "sound", slot=0)))
    assert ask.asked == [["Send to the edit buffer", "Send and store permanently"]]


def test_whole_selection_calls_library_send():
    sender, app, ask = make_sender(index=0)  # noqa: RUF059
    sender.send(
        _bank(
            SourceRow("One", _sound(0), "sound", slot=2),
            SourceRow("Two", _sound(1), "sound", slot=5),
        )
    )
    assert len(app.library_send_calls) == 1
    screen, writes, store = app.library_send_calls[0]
    assert screen == "SCREEN"
    assert writes == {2: _sound(0), 5: _sound(1)}
    assert store is False


def test_permanent_store_mode():
    sender, app, ask = make_sender(index=1)  # noqa: RUF059
    sender.send(_bank(SourceRow("One", _sound(0), "sound", slot=2)))
    assert app.library_send_calls[0][2] is True


def test_ambiguous_falls_back_to_single_import():
    for index, expected in ((0, False), (1, True)):
        sender, app, ask = make_sender(index=index)  # noqa: RUF059
        sender.send(
            _bank(
                SourceRow("One", _sound(0), "sound", slot=2),
                SourceRow("Two", _sound(1), "sound", slot=2),  # duplicate
            )
        )
        assert app.library_send_calls == []
        assert len(app.single_import_calls) == 1
        screen, records, store = app.single_import_calls[0]
        assert screen == "SCREEN"
        assert len(records) == 2
        assert store is expected


def test_cancel_does_nothing():
    sender, app, ask = make_sender(index=None)  # noqa: RUF059
    sender.send(_bank(SourceRow("One", _sound(0), "sound", slot=0)))
    assert app.library_send_calls == []
    assert app.single_import_calls == []


def test_empty_bank_raises():
    sender, app, ask = make_sender()  # noqa: RUF059
    with pytest.raises(ValueError, match="empty"):
        sender.send(_bank())


def test_non_sound_kind_raises():
    sender, app, ask = make_sender()  # noqa: RUF059
    with pytest.raises(ValueError, match="sound"):
        sender.send(_bank(SourceRow("Song", _sound(0), "mix")))


def test_multiple_kinds_raises():
    sender, app, ask = make_sender()  # noqa: RUF059
    with pytest.raises(ValueError, match="more than one kind"):
        sender.send(
            _bank(
                SourceRow("One", _sound(0), "sound"),
                SourceRow("Song", _sound(1), "mix"),
            )
        )


def test_wrong_width_raises():
    sender, app, ask = make_sender()  # noqa: RUF059
    with pytest.raises(ValueError, match="width"):
        sender.send(_bank(SourceRow("One", b"\x00" * 10, "sound", slot=0)))


def test_locked_gate_raises():
    sender, app, ask = make_sender(armed=False)  # noqa: RUF059
    with pytest.raises(ValueError, match="locked"):
        sender.send(_bank(SourceRow("One", _sound(0), "sound", slot=0)))


def test_no_app_raises():
    sender = EnsSender(None, screen="S", ask_mode=AskMode(0))
    with pytest.raises(ValueError, match="app"):
        sender.send(_bank(SourceRow("One", _sound(0), "sound", slot=0)))


def test_no_screen_raises():
    app = FakeApp()
    sender = EnsSender(app, screen=None, ask_mode=AskMode(0))
    with pytest.raises(ValueError, match="screen"):
        sender.send(_bank(SourceRow("One", _sound(0), "sound", slot=0)))


def test_no_send_path_raises():
    app = FakeApp(has_send=False)
    sender = EnsSender(app, screen="S", ask_mode=AskMode(0))
    with pytest.raises(ValueError, match="sound-write path"):
        sender.send(_bank(SourceRow("One", _sound(0), "sound", slot=0)))


def test_no_ask_mode_raises():
    app = FakeApp()
    sender = EnsSender(app, screen="S", ask_mode=None)
    # default ask mode needs push_screen; FakeApp lacks it -> raises
    with pytest.raises(ValueError, match="ask_mode"):
        sender.send(_bank(SourceRow("One", _sound(0), "sound", slot=0)))


def test_declares_sender_only():
    app = FakeApp()
    sender = EnsSender(app, screen="S", ask_mode=AskMode(0))
    assert isinstance(sender, Sender)
    assert not isinstance(sender, CaptureSource)
    assert not isinstance(sender, Previewer)
