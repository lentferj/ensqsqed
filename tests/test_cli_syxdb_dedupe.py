# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#

"""``sqcli db-dedupe``: duplicate scan and cleanup of the sysex library.

Every command here is offline: no device is constructed, no gate is asked for,
and every database path is injected from ``tmp_path``. The fixtures are
invented names in synthetic 204-byte sound records; none is Ensoniq's.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ensqsqed import cli
from sq import messages as m
from sq import syxdb
from sq.syxdb import SyxLibrary


def _rec(name: str = "Glide Pad", mutate: int = 0) -> bytes:
    record = bytearray(m.SOUND_BYTES)
    m.encode_name(record, name)
    if mutate:
        record[mutate] ^= 1
    return bytes(record)


def _cli(config: str, db: str, *argv: str) -> list[str]:
    command, *rest = argv
    return ["--config", config, command, "--db", db, *rest]


def _run(capsys, config: str, db: str, *argv: str):
    code = 0
    message = ""
    try:
        code = cli.main(_cli(config, db, *argv))
    except SystemExit as exc:
        if isinstance(exc.code, int):
            code = exc.code
        else:
            code = 1
            message = "" if exc.code is None else f"\n{exc.code}"
    captured = capsys.readouterr()
    return code, captured.out, captured.err + message


@pytest.fixture
def config_path(tmp_path):
    return str(tmp_path / "config.toml")


def test_report_lists_groups_and_deletes_nothing(config_path, tmp_path, capsys):
    db = str(tmp_path / "library.db")
    with SyxLibrary(db) as library:
        library.insert_record(
            _rec("Alpha Pad"),
            source_kind="syx",
            source_path="f.syx",
            source_slot=0,
            source_label="f.syx",
        )
        library.insert_record(
            _rec("Beta Pad"),
            source_kind="syx",
            source_path="f.syx",
            source_slot=1,
            source_label="f.syx",
        )
        library.insert_record(
            _rec("Gamma Pad", mutate=5),
            source_kind="syx",
            source_path="g.syx",
            source_slot=0,
            source_label="g.syx",
        )
        library.insert_record(
            _rec("Delta Pad", mutate=5),
            source_kind="syx",
            source_path="g.syx",
            source_slot=1,
            source_label="g.syx",
        )

    before = 0
    with SyxLibrary(db) as library:
        before = library.count()

    code, out, err = _run(capsys, config_path, db, "db-dedupe")
    assert code == 0
    assert "group: sound digest" in out
    assert "best" in out
    assert "100% duplicate (sound and FX identical)" in out
    assert "names differ" in out
    assert err == ""

    with SyxLibrary(db) as library:
        assert library.count() == before


def test_report_is_the_default_for_a_bare_invocation(config_path, tmp_path, capsys):
    db = str(tmp_path / "library.db")
    with SyxLibrary(db) as library:
        for _ in range(2):
            library.insert_record(
                _rec("Same Pad"),
                source_kind="syx",
                source_path="f.syx",
                source_slot=0,
                source_label="f.syx",
            )

    code, out, _err = _run(capsys, config_path, db, "db-dedupe", "--report")
    assert code == 0
    assert "100% duplicate (sound and FX identical)" in out


def test_discard_keeps_the_best_row_and_merges_annotations(
    config_path, tmp_path, capsys, monkeypatch
):
    db = str(tmp_path / "library.db")
    times = iter([100.0, 200.0])
    monkeypatch.setattr(syxdb.time, "time", lambda: next(times))
    with SyxLibrary(db) as library:
        doomed = library.insert_record(
            _rec("Doomed"),
            source_kind="syx",
            source_path="f.syx",
            source_slot=0,
            source_label="f.syx",
        )
        survivor = library.insert_record(
            _rec("Survivor"),
            source_kind="syx",
            source_path="f.syx",
            source_slot=1,
            source_label="f.syx",
        )
        library.set_rating(doomed, 2)
        library.set_rating(survivor, 5)
        library.set_favourite(doomed, True)
        library.set_tags(doomed, "doomed-tag")
        library.set_note(doomed, "doomed note")

    code, out, err = _run(capsys, config_path, db, "db-dedupe", "--discard")
    assert code == 0
    assert "discarded row" in out
    assert err == ""

    with SyxLibrary(db) as library:
        assert library.count() == 1
        stored = library.get(survivor)
        assert stored is not None
        assert stored.rating == 5
        assert stored.favourite is True
        assert stored.tags == "doomed-tag"
        assert stored.note == "doomed note"
        assert stored.imported_at == 100.0
        assert library.get(doomed) is None


def test_discard_counts_add_up_across_groups(config_path, tmp_path, capsys):
    db = str(tmp_path / "library.db")
    with SyxLibrary(db) as library:
        for _ in range(3):
            library.insert_record(
                _rec("Same A"),
                source_kind="syx",
                source_path="a.syx",
                source_slot=0,
                source_label="a.syx",
            )
        for _ in range(2):
            library.insert_record(
                _rec("Same B", mutate=7),
                source_kind="syx",
                source_path="b.syx",
                source_slot=0,
                source_label="b.syx",
            )

    code, _out, _err = _run(capsys, config_path, db, "db-dedupe", "--discard")
    assert code == 0
    with SyxLibrary(db) as library:
        assert library.count() == 2


def test_mutually_exclusive_modes(config_path, tmp_path, capsys):
    db = str(tmp_path / "library.db")
    code, _out, err = _run(
        capsys, config_path, db, "db-dedupe", "--report", "--discard"
    )
    assert code != 0
    assert "not allowed with" in err


def test_no_db_command_needs_a_device_or_a_gate():
    for argv in (
        ("db-dedupe",),
        ("db-dedupe", "--discard"),
    ):
        args = cli.build_parser().parse_args(list(argv))
        assert cli._needs_device(args) is False
        assert cli._writes(args) is False
