# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.

"""EnsPreviewer: the edit-buffer load, its read-back and the audition."""

from __future__ import annotations

import threading

import pytest

from ensqsqed.demo import DemoDevice
from ensqsqed.gate import EditGate
from ensqsqed.syxdblib import EnsPreviewer
from sq import messages as m
from vinsynlib.ui.library import (
    PREVIEW_FAILED,
    PREVIEW_MISMATCH,
    PREVIEW_REFUSED,
    PREVIEW_VERIFIED,
    CaptureSource,
    Previewer,
    Sender,
)
from vinsynlib.ui.work import BusyGate


class DifferingDemo(DemoDevice):
    def read_current_sound(self, *, timeout=None):
        return bytes([0] * m.SOUND_BYTES)


class BrokenLoad(DemoDevice):
    def send_sound_current(self, raw, *, verify=False, timeout=None):
        raise TimeoutError("no reply to the edit buffer load")


class DeafAudition(DemoDevice):
    def audition_notes(self, **kwargs):
        super().audition_notes(**kwargs)
        raise RuntimeError("no voices")


_UNSET = object()


def make_previewer(
    device, *, armed=True, write_gate=_UNSET, exchange=None, autoplay=None
):
    if write_gate is _UNSET:
        write_gate = EditGate(armed=armed)
    return EnsPreviewer(
        device,
        exchange=exchange if exchange is not None else threading.Lock(),
        busy_gate=BusyGate(),
        write_gate=write_gate,
        autoplay=autoplay,
    )


def _record(device):
    return device._banks["INT"][0]


def test_verified_no_audition():
    device = DemoDevice()
    previewer = make_previewer(device)
    rec = device._banks["INT"][0]
    result = previewer.preview(rec, "sound")
    assert result.outcome == PREVIEW_VERIFIED
    assert result.detail == ""
    assert result.played is False
    assert len(device.send_sound_current_log) == 1


def test_audition_when_armed():
    device = DemoDevice()
    previewer = make_previewer(device, autoplay=lambda: True)
    rec = device._banks["INT"][0]
    result = previewer.preview(rec, "sound")
    assert result.outcome == PREVIEW_VERIFIED
    assert result.played is True
    assert len(device.audition_log) == 1


def test_failed_audition_does_not_change_verdict():
    device = DeafAudition()
    previewer = make_previewer(device, autoplay=lambda: True)
    rec = device._banks["INT"][0]
    result = previewer.preview(rec, "sound")
    assert result.outcome == PREVIEW_VERIFIED
    assert result.played is False
    assert "audition failed" in result.detail
    assert "no voices" in result.detail


def test_mismatch_offsets():
    device = DifferingDemo()
    previewer = make_previewer(device)
    rec = DemoDevice()._banks["INT"][0]
    result = previewer.preview(rec, "sound")
    assert result.outcome == PREVIEW_MISMATCH
    assert "10" in result.detail or "0" in result.detail


def test_locked_gate_refuses():
    device = DemoDevice()
    previewer = make_previewer(device, armed=False)
    rec = device._banks["INT"][0]
    result = previewer.preview(rec, "sound")
    assert result.outcome == PREVIEW_REFUSED
    assert "press w" in result.detail.lower() or "locked" in result.detail.lower()


def test_missing_gate_refuses():
    device = DemoDevice()
    previewer = make_previewer(device, write_gate=None)
    rec = device._banks["INT"][0]
    result = previewer.preview(rec, "sound")
    assert result.outcome == PREVIEW_REFUSED
    assert result.detail == "write gate is locked (press w)"


def test_busy_exchange_refuses():
    device = DemoDevice()
    exchange = threading.Lock()
    previewer = make_previewer(device, exchange=exchange)
    assert exchange.acquire(blocking=False)
    try:
        rec = device._banks["INT"][0]
        result = previewer.preview(rec, "sound")
        assert result.outcome == PREVIEW_REFUSED
        assert result.detail == "busy"
    finally:
        exchange.release()


def test_failed_exchange():
    device = BrokenLoad()
    previewer = make_previewer(device)
    rec = DemoDevice()._banks["INT"][0]
    result = previewer.preview(rec, "sound")
    assert result.outcome == PREVIEW_FAILED
    assert "no reply" in result.detail


def test_non_sound_kind_refuses():
    device = DemoDevice()
    previewer = make_previewer(device)
    rec = device._banks["INT"][0]
    result = previewer.preview(rec, "mix")
    assert result.outcome == PREVIEW_REFUSED
    assert "mix" in result.detail


def test_exchange_released():
    device = DemoDevice()
    exchange = threading.Lock()
    for prev in (
        make_previewer(device, exchange=exchange),
        make_previewer(device, armed=False, exchange=exchange),
        make_previewer(DifferingDemo(), exchange=exchange),
        make_previewer(BrokenLoad(), exchange=exchange),
    ):
        prev.preview(DemoDevice()._banks["INT"][0], "sound")
        assert not exchange.locked()


def test_declares_preview_only():
    previewer = make_previewer(DemoDevice())
    assert isinstance(previewer, Previewer)
    assert not isinstance(previewer, CaptureSource)
    assert not isinstance(previewer, Sender)
