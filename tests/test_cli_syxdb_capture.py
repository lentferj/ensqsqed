# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# ensqsqed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.
#
# ensqsqed is distributed in the hope that it will be useful, but WITHOUT ANY
# WARRANTY; without even the implied warranty of MERCHANTABILITY OR FITNESS
# FOR A PARTICULAR PURPOSE. See the GNU General Public License for more
# details.

"""``sqcli db-capture``: the device read that fills the library.

The unit here is a fake behind the CLI's one ``_connect`` seam: eighty
synthetic 204-byte INT records with invented names, one per slot, and no
port, no writes and no gate. The sweep is checked at the device boundary as
well as in the store, so a slot that was never asked for cannot pass as a
captured sound. Duplicate tests capture twice into the same database, where
every hit is the new row's own earlier capture; the annotation tests use a
favourites store injected by path, never the user's real one.
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

import pytest

from ensqsqed import cli
from sq import favorites as favmod
from sq import messages as m
from sq.syxdb import SyxLibrary

SOUNDS = 80


def _record(slot: int) -> bytes:
    """A distinct synthetic record, with an invented name, for one slot."""
    record = bytearray(m.SOUND_BYTES)
    m.encode_name(record, f"Captured Tone {slot:02d}")
    record[20] = slot  # sound bytes differ, so slots never self-duplicate
    return bytes(record)


class FakeDevice:
    """The SQ-R's INT bank, without a unit behind it.

    It answers the bridge's one-slot read, logs every slot it was asked for,
    and can be told to keep silent on one slot -- the outcome the command has
    to name rather than invent bytes for. No write primitive is provided: if
    capture grows one, this fake will not answer it.
    """

    def __init__(self, *, missing: Optional[int] = None) -> None:
        self.channel = 0
        self.port: Optional[str] = None
        self.recv_port: Optional[str] = None
        self.missing = missing
        self.requests: List[int] = []
        self._records = {slot: _record(slot) for slot in range(SOUNDS)}

    def backup_single_sound(self, group_id: str, slot_number: int) -> bytes:
        assert group_id == "INT"
        self.requests.append(slot_number)
        if slot_number == self.missing:
            raise TimeoutError(f"no reply for INT slot {slot_number:03d}")
        return self._records[slot_number]

    def close(self) -> None:
        pass


@pytest.fixture
def config_path(tmp_path):
    """Keep channel/config reads beside the test, not in the checkout."""
    return str(tmp_path / "config.toml")


@pytest.fixture
def device(monkeypatch) -> FakeDevice:
    """The fake unit behind the CLI's one seam for opening one."""
    fake = FakeDevice()
    monkeypatch.setattr(cli, "_connect", lambda *args, **kwargs: fake)
    return fake


def _run(capsys, config: str, db: str, *argv: str, favorites: Optional[str] = None):
    """Run one invocation with the config, library and favourites injected."""
    command, *rest = argv
    code = 0
    message = ""
    global_options = ["--favorites", favorites] if favorites is not None else []
    try:
        code = cli.main(
            [
                "--config",
                config,
                *global_options,
                command,
                "--db",
                db,
                *rest,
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


def _rows(db: str):
    with SyxLibrary(db) as library:
        return library.list_records(order="id")


def _use(device: FakeDevice, monkeypatch) -> FakeDevice:
    """Swap in a configured fake for a test that needs its own."""
    monkeypatch.setattr(cli, "_connect", lambda *args, **kwargs: device)
    return device


class TestCapture:
    def test_a_full_sweep_inserts_eighty_sounds_from_the_unit(
        self, config_path, tmp_path, device, capsys
    ):
        db = str(tmp_path / "library.db")

        code, out, err = _run(capsys, config_path, db, "db-capture")
        assert code == 0
        assert "inserted 80" in out
        assert "library now holds 80 sound(s)" in out
        assert "capturing INT sounds 16/80" in err
        assert "capturing INT sounds 80/80" in err
        assert "warning" not in err.lower()

        # All eighty slots were requested, in order, and nothing was written.
        assert device.requests == list(range(SOUNDS))
        rows = _rows(db)
        assert len(rows) == SOUNDS
        assert [row.source_slot for row in rows] == list(range(SOUNDS))
        assert [row.name for row in rows] == [
            f"Captured Tone {slot:02d}" for slot in range(SOUNDS)
        ]
        for row in rows:
            assert row.source_kind == "device"
            assert row.source_label == "device"
            assert row.source_path == ""

    def test_slot_flags_capture_exactly_those_slots_in_order(
        self, config_path, tmp_path, device, capsys
    ):
        db = str(tmp_path / "library.db")

        code, out, _err = _run(
            capsys, config_path, db, "db-capture", "--slot", "5", "--slot", "0"
        )
        assert code == 0
        assert "inserted 2" in out
        # Named slots come out in slot order, whatever order the flags had.
        assert device.requests == [0, 5]
        assert [row.source_slot for row in _rows(db)] == [0, 5]

        second = str(tmp_path / "second.db")
        device.requests.clear()
        code, out, _err = _run(
            capsys, config_path, second, "db-capture", "--slot", "3", "--slot", "3"
        )
        assert code == 0
        assert "inserted 1" in out
        assert device.requests == [3]
        assert [row.source_slot for row in _rows(second)] == [3]

    @pytest.mark.parametrize(
        "value, expected",
        [
            ("80", "slot is 0-79"),
            ("-1", "slot is 0-79"),
            ("abc", "is not a number"),
        ],
    )
    def test_an_out_of_range_slot_is_refused_before_any_request(
        self, tmp_path, monkeypatch, capsys, value, expected
    ):
        fake = _use(FakeDevice(), monkeypatch)
        db = str(tmp_path / "library.db")
        config = str(tmp_path / "config.toml")

        code, _out, err = _run(capsys, config, db, "db-capture", "--slot", value)
        assert code != 0
        assert expected in err
        assert fake.requests == []
        assert not Path(db).exists()

    def test_capture_needs_a_device_but_not_the_write_gate(self):
        args = cli.build_parser().parse_args(["db-capture", "--db", "library.db"])
        assert cli._needs_device(args) is True
        assert cli._writes(args) is False


class TestCaptureDuplicates:
    def _captured(self, config_path, tmp_path, device, capsys):
        db = str(tmp_path / "library.db")
        code, out, err = _run(capsys, config_path, db, "db-capture")
        assert code == 0
        assert "inserted 80" in out
        assert "warning" not in err.lower()
        return db

    def test_a_second_capture_matches_its_own_earlier_rows(
        self, config_path, tmp_path, device, capsys
    ):
        db = self._captured(config_path, tmp_path, device, capsys)

        code, out, err = _run(capsys, config_path, db, "db-capture")
        assert code == 0
        assert len(_rows(db)) == 160
        assert "inserted 80" in out
        assert "80 duplicate warning(s)" in out
        assert err.count("100% duplicate") == 80
        for slot in range(SOUNDS):
            assert f'slot {slot:03d} "Captured Tone {slot:02d}"' in err
        # Each warning names the row the first capture stored.
        for row_id in range(1, SOUNDS + 1):
            assert f"matches row {row_id}" in err

    def test_discard_skips_a_full_hit(self, config_path, tmp_path, device, capsys):
        db = self._captured(config_path, tmp_path, device, capsys)

        code, out, err = _run(capsys, config_path, db, "db-capture", "--discard")
        assert code == 0
        assert len(_rows(db)) == SOUNDS
        assert "inserted 0" in out
        assert "skipped 80 full duplicate(s)" in out
        assert "-> skip: 100% duplicate (sound and FX identical)" in out
        assert "warning" not in err.lower()

    def test_no_dupe_check_inserts_eighty_more(
        self, config_path, tmp_path, device, capsys
    ):
        db = self._captured(config_path, tmp_path, device, capsys)

        code, out, err = _run(capsys, config_path, db, "db-capture", "--no-dupe-check")
        assert code == 0
        assert len(_rows(db)) == 160
        assert "inserted 80" in out
        assert "warning" not in err.lower()

    def test_the_policies_are_mutually_exclusive(
        self, config_path, tmp_path, device, capsys
    ):
        code, _out, err = _run(
            capsys,
            config_path,
            str(tmp_path / "library.db"),
            "db-capture",
            "--no-dupe-check",
            "--discard-full",
        )
        assert code != 0
        assert "not allowed with" in err

    def test_discard_alias_joins_the_policy_mutex(
        self, config_path, tmp_path, device, capsys
    ):
        # The old spelling is a policy flag like any other: naming it
        # beside one of the canonical flags is an argparse error, never
        # a silent last-flag-wins.
        for other in ("--no-dupe-check", "--discard-full", "--discard-sound"):
            code, _out, err = _run(
                capsys,
                config_path,
                str(tmp_path / "library.db"),
                "db-capture",
                "--discard",
                other,
            )
            assert code != 0
            assert "not allowed with" in err


class TestCaptureFailures:
    def test_a_silent_slot_is_named_and_skipped(
        self, config_path, tmp_path, monkeypatch, capsys
    ):
        fake = _use(FakeDevice(missing=3), monkeypatch)
        db = str(tmp_path / "library.db")

        code, out, err = _run(
            capsys,
            config_path,
            db,
            "db-capture",
            "--slot",
            "2",
            "--slot",
            "3",
            "--slot",
            "4",
        )
        assert code == 1
        assert fake.requests == [2, 3, 4]
        assert [row.source_slot for row in _rows(db)] == [2, 4]
        assert "error: cannot read INT slot 003: no reply for INT slot 003" in err
        assert "1 slot(s) could not be read: 003" in out
        assert "inserted 2" in out


class TestCaptureAnnotations:
    def test_a_favourite_slot_carries_its_annotations_into_the_new_row(
        self, config_path, tmp_path, device, capsys
    ):
        db = str(tmp_path / "library.db")
        fav_path = str(tmp_path / "favorites.db")
        with favmod.Favorites(fav_path) as favourites:
            # Favourites number slots from one; INT slot 3 is INT:04.
            favourites.add(
                "INT",
                4,
                name="Captured Tone 03",
                rating=4,
                tags="warm, pad",
                note="from the main browser",
            )

        code, _out, _err = _run(
            capsys,
            config_path,
            db,
            "db-capture",
            "--slot",
            "3",
            "--slot",
            "4",
            favorites=fav_path,
        )
        assert code == 0

        rows = {row.source_slot: row for row in _rows(db)}
        assert rows[3].favourite is True
        assert rows[3].rating == 4
        assert rows[3].tags == "warm, pad"
        assert rows[3].note == "from the main browser"
        assert rows[4].favourite is False
        assert rows[4].rating == 0
        assert rows[4].tags == ""
        assert rows[4].note == ""

        # The copy is one-time, not a link to the favourites store.
        with favmod.Favorites(fav_path) as favourites:
            favourites.set_rating("INT", 4, 1)
        assert _rows(db)[0].rating == 4

    def test_no_explicit_favorites_opens_no_store(
        self, config_path, tmp_path, device, monkeypatch, capsys
    ):
        def _no_store(*_args, **_kwargs):
            raise AssertionError("capture must not open the real favourites store")

        monkeypatch.setattr(favmod, "Favorites", _no_store)
        db = str(tmp_path / "library.db")
        code, _out, _err = _run(capsys, config_path, db, "db-capture", "--slot", "3")
        assert code == 0
        row = _rows(db)[0]
        assert (row.favourite, row.rating, row.tags, row.note) == (
            False,
            0,
            "",
            "",
        )

    def test_a_missing_favorites_file_is_not_created(
        self, config_path, tmp_path, device, capsys
    ):
        fav_path = str(tmp_path / "absent-favorites.db")
        db = str(tmp_path / "library.db")
        code, _out, _err = _run(
            capsys,
            config_path,
            db,
            "db-capture",
            "--slot",
            "3",
            favorites=fav_path,
        )
        assert code == 0
        assert not Path(fav_path).exists()
        assert _rows(db)[0].favourite is False
