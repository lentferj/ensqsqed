# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# ensqsqed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.

"""``sqcli db-send``: library sounds to the unit's INT group.

The unit here is a fake behind the CLI's one ``_connect`` seam, exposing
the existing write primitives with read-back. The library is injected by
path, filled with synthetic records carrying invented names.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, List, Optional

import pytest

from ensqsqed import cli
from sq import bridge as b
from sq import messages as m
from sq.syxdb import SyxLibrary

SOUNDS = 4


def _record(slot: int, name: Optional[str] = None) -> bytes:
    if name is None:
        name = f"Send Tone {slot:02d}"
    record = bytearray(m.SOUND_BYTES)
    m.encode_name(record, name)
    record[20] = slot + 1
    return bytes(record)


class FakeDevice:
    """A fake SQ-R that stores INT sounds and reads them back."""

    def __init__(self) -> None:
        self.channel = 0
        self.port: Optional[str] = None
        self.recv_port: Optional[str] = None
        self._bank: Dict[int, bytes] = {}
        self.send_calls: List[Dict[int, bytes]] = []
        self.store_calls: List[Dict[int, bytes]] = []
        self.selected = None
        self.edit_buffer: Optional[bytes] = None
        self.select_calls = []
        self.edit_writes: List[tuple] = []

    def select(self, slot) -> None:
        self.selected = slot
        self.select_calls.append(slot)
        self.edit_buffer = self._bank.get(slot.number - 1)

    def read_current_sound(self, *, timeout=None) -> bytes:
        assert self.edit_buffer is not None
        return self.edit_buffer

    def send_sound_current(self, raw, *, verify=False, timeout=None) -> Optional[bytes]:
        slot = None if self.selected is None else self.selected.number - 1
        self.edit_writes.append((slot, bytes(raw)))
        self.edit_buffer = bytes(raw)
        return self.read_current_sound(timeout=timeout) if verify else None

    def read_bank(self, group_id: str, timeout=None) -> Dict[int, bytes]:
        assert group_id == "INT"
        return dict(self._bank)

    def send_sound_slots(
        self, group_id, assignments, *, verify=True, timeout=None
    ) -> b.SoundBankWrite:
        assignments = dict(assignments)
        self.send_calls.append(assignments)
        for slot, raw in assignments.items():
            self._bank[slot] = raw
        slots = tuple(sorted(assignments))
        read_back = self.read_bank(group_id) if verify else None
        diff = (
            tuple(s for s in slots if read_back.get(s) != assignments[s])
            if verify
            else ()
        )
        return b.SoundBankWrite(
            group=group_id,
            slots_written=slots,
            verified=(len(diff) == 0),
            diff_slots=diff,
            read_back=read_back,
        )

    def store_sound_slots(self, group_id, assignments, **kwargs) -> b.SoundBankWrite:
        assignments = dict(assignments)
        self.store_calls.append(assignments)
        for slot, raw in assignments.items():
            self._bank[slot] = raw
        slots = tuple(sorted(assignments))
        read_back = self.read_bank(group_id)
        diff = tuple(s for s in slots if read_back.get(s) != assignments[s])
        return b.SoundBankWrite(
            group=group_id,
            slots_written=slots,
            verified=(len(diff) == 0),
            diff_slots=diff,
            read_back=read_back,
        )

    def close(self) -> None:
        pass


@pytest.fixture
def config_path(tmp_path):
    return str(tmp_path / "config.toml")


@pytest.fixture
def device(monkeypatch) -> FakeDevice:
    fake = FakeDevice()
    monkeypatch.setattr(cli, "_connect", lambda *args, **kwargs: fake)
    return fake


def _run(capsys, config, db, *argv, **kw):
    favorites = kw.pop("favorites", None)
    global_options = ["--favorites", favorites] if favorites is not None else []
    argv = list(argv)
    code = 0
    message = ""
    try:
        code = cli.main(
            [
                "--config",
                config,
                *global_options,
                *argv[:1],
                "--db",
                db,
                *argv[1:],
            ]
        )
    except SystemExit as exc:
        if isinstance(exc.code, int):
            code = exc.code
        else:
            code = 1
            message = "" if exc.code is None else f"\n{exc.code}"
    captured = capsys.readouterr()
    return code, captured.out, captured.err + message


def _rows(db):
    with SyxLibrary(db) as library:
        return library.list_records(order="id")


def _seed(db, n=SOUNDS):
    with SyxLibrary(db) as library:
        for slot in range(n):
            library.insert_record(
                _record(slot),
                source_kind="test",
                source_path="",
                source_slot=slot,
                source_label="t",
            )
        return list(range(1, n + 1))


class TestDryRun:
    def test_dry_run_prints_plan_without_device(self, tmp_path, capsys, monkeypatch):
        db = str(tmp_path / "lib.db")
        _seed(db)

        # No device seam: _connect must not be called.
        def _boom(*a, **k):
            raise AssertionError("dry-run must not connect")

        monkeypatch.setattr(cli, "_connect", _boom)
        cfg = str(tmp_path / "cfg.toml")
        code, out, _err = _run(capsys, cfg, db, "db-send", "--dry-run")
        assert code == 0
        assert "dry run" in out
        for slot in range(SOUNDS):
            assert f"Send Tone {slot:02d}" in out


class TestRefused:
    def test_refused_without_yes(
        self, config_path, tmp_path, device, capsys, monkeypatch
    ):
        db = str(tmp_path / "lib.db")
        _seed(db)
        monkeypatch.setattr("builtins.input", lambda *a: "n")
        code, out, _err = _run(capsys, config_path, db, "db-send")
        assert code == 0
        assert "nothing sent" in out
        assert device.send_calls == []
        assert device.store_calls == []


class TestSend:
    def test_send_lands_in_right_slots_with_readback(
        self, config_path, tmp_path, device, capsys
    ):
        db = str(tmp_path / "lib.db")
        _seed(db)
        code, out, _err = _run(capsys, config_path, db, "db-send", "--yes")
        assert code == 0
        assert device.edit_writes, "edit-buffer primitive not called"
        assert [slot for slot, _raw in device.edit_writes] == list(range(SOUNDS))
        # default: each row into its source_slot
        for slot, raw in device.edit_writes:
            assert raw == _record(slot)
        assert device.send_calls == []
        assert "ok" in out
        assert "sent" in out

    def test_edit_buffer_send_leaves_stored_bank_unchanged(
        self, config_path, tmp_path, device, capsys
    ):
        db = str(tmp_path / "lib.db")
        _seed(db)
        code, out, _err = _run(capsys, config_path, db, "db-send", "--yes")
        assert code == 0
        assert "ok" in out
        # A type-02 dump lands in the edit buffer, not the stored bank.
        assert device._bank == {}
        assert device.send_calls == []
        assert device.edit_writes == [(slot, _record(slot)) for slot in range(SOUNDS)]
        assert device.edit_buffer == _record(SOUNDS - 1)

    def test_store_permanently_uses_store_primitive(
        self, config_path, tmp_path, device, capsys
    ):
        db = str(tmp_path / "lib.db")
        _seed(db)
        code, _out, _err = _run(
            capsys, config_path, db, "db-send", "--store-permanently", "--yes"
        )
        assert code == 0
        assert device.store_calls
        assert not device.send_calls
        assert not device.edit_writes

    def test_sound_flag_maps_id_to_destination(
        self, config_path, tmp_path, device, capsys
    ):
        db = str(tmp_path / "lib.db")
        _seed(db)
        code, _out, _err = _run(
            capsys,
            config_path,
            db,
            "db-send",
            "--sound",
            "1=5",
            "--sound",
            "2=6",
            "--yes",
        )
        assert code == 0
        writes = dict(device.edit_writes)
        assert set(writes) == {5, 6}
        assert writes[5] == _record(0)
        assert writes[6] == _record(1)

    def test_filtered_out_id_is_usage_error(
        self, config_path, tmp_path, device, capsys
    ):
        db = str(tmp_path / "lib.db")
        _seed(db)
        code, _out, err = _run(
            capsys,
            config_path,
            db,
            "db-send",
            "--rating-at-least",
            "5",
            "--sound",
            "2=3",
            "--dry-run",
        )
        # row 2 has rating 0, filtered out
        assert code == 2
        assert "does not match the selection filters" in err

    def test_destination_out_of_range_is_usage_error(
        self, config_path, tmp_path, device, capsys
    ):
        db = str(tmp_path / "lib.db")
        _seed(db)
        code, _out, err = _run(
            capsys, config_path, db, "db-send", "--sound", "1=80", "--dry-run"
        )
        assert code == 2
        assert "destination slot" in err


class TestClassification:
    def test_needs_device_and_is_write(self):
        args = cli.build_parser().parse_args(["db-send", "--db", "x.db"])
        assert cli._needs_device(args) is True
        assert cli._writes(args) is True

    def test_dry_run_needs_no_device(self):
        args = cli.build_parser().parse_args(["db-send", "--dry-run", "--db", "x.db"])
        assert cli._needs_device(args) is False
