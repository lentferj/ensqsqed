# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.

"""EnsCaptureSource: the capture sweep as the library's CaptureSource."""

from __future__ import annotations

import threading

import pytest

from ensqsqed.demo import DemoDevice
from ensqsqed.gate import EditGate
from ensqsqed.syxdblib import EnsCaptureSource
from sq import banks, messages
from vinsynlib.ui.library import CaptureSource, Previewer, Sender
from vinsynlib.ui.work import BusyGate


class ExplodingGate:
    def check(self):
        return None

    def is_busy(self):
        return False

    def __enter__(self):
        raise RuntimeError("the session is wedged")

    def __exit__(self, *_args):
        return None


class CaptureDevice(DemoDevice):
    def __init__(self, *, missing: int | None = None, **kwargs):
        super().__init__(**kwargs)
        self.missing = missing
        self.requests: list[int] = []
        for slot in range(banks.SOUNDS_PER_GROUP):
            self._banks["INT"][slot] = bytes([slot & 0xFF]) * messages.SOUND_BYTES

    def backup_single_sound(self, group_id: str, slot: int) -> bytes:
        assert group_id == "INT"
        self.requests.append(slot)
        if slot == self.missing:
            raise TimeoutError(f"no reply for INT slot {slot:03d}")
        return self._banks["INT"][slot]

    def select(self, target):
        if target.group_id == "INT" and target.number - 1 == self.missing:
            raise TimeoutError(f"no reply for INT slot {target.number - 1:03d}")
        super().select(target)
        self.requests.append(target.number - 1)

    def read_current_sound(self, *, timeout=None):
        if self.selected is None:
            return self._banks["INT"][0]
        slot = self.selected.number - 1
        return self._banks["INT"][slot]


def make_source(device, *, exchange=None, busy_gate=None, is_busy=None, favorites=None):
    return EnsCaptureSource(
        device,
        exchange=exchange if exchange is not None else threading.Lock(),
        busy_gate=busy_gate if busy_gate is not None else BusyGate(),
        is_busy=is_busy,
        favorites=favorites,
    )


def test_sweep_reads_0_to_79():
    device = CaptureDevice()
    source = make_source(device)
    items = source.items()
    assert device.requests == list(range(banks.SOUNDS_PER_GROUP))
    assert [item.slot for item in items] == list(range(banks.SOUNDS_PER_GROUP))


def test_items_carry_slot_name_record_and_kind():
    device = CaptureDevice()
    source = make_source(device)
    items = source.items()
    assert source.label() == "device"
    for item in items:
        assert item.kind == "sound"
        assert len(item.record) == messages.SOUND_BYTES


def test_failed_slot_named_and_rest_arrive():
    device = CaptureDevice(missing=3)
    source = make_source(device)
    items = source.items()
    assert 3 not in [i.slot for i in items]
    assert source.failures[0][0] == 3
    assert "no reply" in source.failures[0][1]


def test_exchange_released():
    device = CaptureDevice(missing=3)
    exchange = threading.Lock()
    source = make_source(device, exchange=exchange)
    source.items()
    assert not exchange.locked()
    assert exchange.acquire(blocking=False)
    exchange.release()


def test_a_refused_sweep_clears_the_previous_failures():
    # A sweep that never started must not hand the screen the last
    # sweep's unread slots: the failures list is this sweep's report.
    device = CaptureDevice(missing=3)
    state = {"busy": False}
    source = make_source(device, is_busy=lambda: state["busy"])
    source.items()
    assert source.failures
    state["busy"] = True
    with pytest.raises(ValueError, match="busy"):
        source.items()
    assert source.failures == []


def test_busy_exchange_refuses():
    device = CaptureDevice()
    exchange = threading.Lock()
    source = make_source(device, exchange=exchange)
    assert exchange.acquire(blocking=False)
    try:
        with pytest.raises(ValueError, match="busy"):
            source.items()
        assert device.requests == []
    finally:
        exchange.release()


def test_busy_flag_refuses():
    device = CaptureDevice()
    source = make_source(device, is_busy=lambda: True)
    with pytest.raises(ValueError, match="busy"):
        source.items()


def test_no_device_refuses():
    source = make_source(None)
    with pytest.raises(ValueError, match="no device"):
        source.items()


def test_exchange_failure_ends_as_value_error():
    device = CaptureDevice()
    exchange = threading.Lock()
    source = make_source(device, exchange=exchange, busy_gate=ExplodingGate())
    with pytest.raises(ValueError, match="capture sweep failed"):
        source.items()
    assert not exchange.locked()


def test_declares_capture_only():
    source = make_source(CaptureDevice())
    assert isinstance(source, CaptureSource)
    assert not isinstance(source, Sender)
    assert not isinstance(source, Previewer)
