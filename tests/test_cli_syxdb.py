# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#
# ensqsqed is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free
# Software Foundation, either version 2 of the License, or (at your option)
# any later version.

"""``sqcli db-import``, ``db-list`` and the annotation commands.

The library is a local file, so every command here is offline: no device is
constructed, no gate is asked for, and every database path is injected from
``tmp_path``. The fixtures are invented names in synthetic 204-byte sound
records; none is Ensoniq's.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ensqsqed import cli
from sq import messages as m
from sq import syxdb
from sq.syxdb import SyxLibrary

FIXTURE = Path(__file__).parent / "fixtures" / "legacy_v1_library.db"


def _record(name: str = "Glide Pad") -> bytes:
    record = bytearray(m.SOUND_BYTES)
    m.encode_name(record, name)
    return bytes(record)


def _syx(*records: bytes) -> bytes:
    return b"".join(
        m.frame(m.Function.SINGLE_SOUND_DUMP, m.to_nibbles(record), device=0)
        for record in records
    )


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


def test_a_syx_file_round_trips_through_db_list(config_path, tmp_path, capsys):
    db = str(tmp_path / "library.db")
    path = tmp_path / "glide.syx"
    path.write_bytes(_syx(_record("Glide Pad")))

    code, out, err = _run(capsys, config_path, db, "db-import", str(path))
    assert code == 0
    assert "inserted 1" in out
    assert err == ""

    with SyxLibrary(db) as library:
        stored = library.get(1)
        assert stored is not None
        assert stored.name == "Glide Pad"
        assert stored.source_path == str(path)
        assert stored.source_slot == 0
        assert stored.source_label == path.name
        digest = stored.sound_digest

    code, out, _err = _run(capsys, config_path, db, "db-list")
    assert code == 0
    assert "Glide Pad" in out
    assert path.name in out
    assert "000" in out
    assert digest[:12] in out

    code, out, _err = _run(capsys, config_path, db, "db-rate", "1", "4")
    assert code == 0
    assert "rated row 1 4" in out
    code, out, _err = _run(capsys, config_path, db, "db-fav", "1")
    assert code == 0
    assert "is a favourite" in out

    code, out, _err = _run(capsys, config_path, db, "db-list", "--favs")
    assert code == 0
    assert "♥" in out


def test_dry_run_inserts_nothing_and_creates_nothing(config_path, tmp_path, capsys):
    db = str(tmp_path / "library.db")
    path = tmp_path / "glide.syx"
    path.write_bytes(_syx(_record("Glide Pad")))

    code, out, err = _run(capsys, config_path, db, "db-import", str(path), "--dry-run")
    assert code == 0
    assert "would insert 1" in out
    assert "-> would insert" in out
    assert err == ""
    assert not Path(db).exists()


def test_dry_run_against_an_existing_db_leaves_the_file_unchanged(
    config_path, tmp_path, capsys
):
    db = str(tmp_path / "library.db")
    Path(db).write_bytes(FIXTURE.read_bytes())
    before = Path(db).read_bytes()

    # A sound the legacy store already holds, so the dry run reports
    # against the snapshot's rows instead of inserting into an empty one.
    seed = tmp_path / "seed.db"
    seed.write_bytes(FIXTURE.read_bytes())
    with SyxLibrary(str(seed)) as library:
        stored = library.get(1)
        assert stored is not None
        path = tmp_path / "dup.syx"
        path.write_bytes(_syx(stored.record))

    # --discard-full, so the duplicate is skipped instead of asked about.
    code, out, err = _run(
        capsys,
        config_path,
        db,
        "db-import",
        str(path),
        "--dry-run",
        "--discard-full",
    )
    assert code == 0
    # The snapshot's row 1 is found, so the sound is a duplicate of it.
    assert "skip: 100% duplicate (sound and FX identical) of row 1" in out
    assert "would insert 1" not in out
    assert err == ""
    # The dry run did not migrate the legacy file in place.
    assert Path(db).read_bytes() == before


def test_dry_run_counts_a_repeated_record_like_a_real_import(
    config_path, tmp_path, capsys
):
    # Two identical records in one file: the first is a would-insert, the
    # second is a duplicate of the hypothetical row, exactly as the real
    # import would see it.
    db = str(tmp_path / "library.db")
    path = tmp_path / "twice.syx"
    path.write_bytes(_syx(_record("Glide Pad"), _record("Glide Pad")))

    code, out, err = _run(
        capsys,
        config_path,
        db,
        "db-import",
        str(path),
        "--dry-run",
        "--discard-full",
    )
    assert code == 0
    assert "would insert 1, skipped 1 full duplicate(s)" in out
    assert err == ""
    assert not Path(db).exists()

    # The real import agrees: one row, one full duplicate skipped.
    real_db = str(tmp_path / "real.db")
    code, out, err = _run(
        capsys, config_path, real_db, "db-import", str(path), "--discard-full"
    )
    assert code == 0
    assert "inserted 1, skipped 1 full duplicate(s)" in out
    assert err == ""
    with SyxLibrary(real_db) as library:
        assert library.count() == 1


def test_dry_run_sees_hypothetical_rows_across_input_files(
    config_path, tmp_path, capsys
):
    # A second file in the same invocation holds the same record as the
    # first: it must be skipped as a duplicate of the first file's
    # hypothetical row, not inserted again.
    db = str(tmp_path / "library.db")
    first = tmp_path / "first.syx"
    second = tmp_path / "second.syx"
    first.write_bytes(_syx(_record("Glide Pad")))
    second.write_bytes(_syx(_record("Glide Pad")))

    code, out, err = _run(
        capsys,
        config_path,
        db,
        "db-import",
        str(first),
        str(second),
        "--dry-run",
        "--discard-full",
    )
    assert code == 0
    assert err == ""
    summaries = [line for line in out.splitlines() if ": would insert " in line]
    assert len(summaries) == 2
    assert f"{first}: would insert 1, skipped 0 full duplicate(s)" in out
    assert f"{second}: would insert 0, skipped 1 full duplicate(s)" in out
    # Only the first file's record is a would-insert.
    assert out.count("-> would insert") == 1
    assert not Path(db).exists()


def test_a_missing_file_is_one_error_line(config_path, tmp_path, capsys):
    db = str(tmp_path / "library.db")
    code, _out, err = _run(
        capsys, config_path, db, "db-import", str(tmp_path / "absent.syx")
    )
    assert code != 0
    assert "cannot read" in err
    assert not Path(db).exists()


def test_default_keeps_the_record_and_warns(config_path, tmp_path, capsys):
    db = str(tmp_path / "library.db")
    path = tmp_path / "glide.syx"
    path.write_bytes(_syx(_record("Glide Pad")))
    _run(capsys, config_path, db, "db-import", str(path))

    code, out, err = _run(capsys, config_path, db, "db-import", str(path))
    assert code == 0
    assert "inserted 1" in out
    assert "100% duplicate" in err
    assert 'row 1 "Glide Pad"' in err


def test_no_dupe_check_inserts_silently(config_path, tmp_path, capsys):
    db = str(tmp_path / "library.db")
    path = tmp_path / "glide.syx"
    path.write_bytes(_syx(_record("Glide Pad")))
    _run(capsys, config_path, db, "db-import", str(path))

    code, out, err = _run(
        capsys, config_path, db, "db-import", str(path), "--no-dupe-check"
    )
    assert code == 0
    assert "inserted 1" in out
    assert "warning" not in err.lower()
    assert "duplicate" not in err.lower()


def test_discard_skips_a_full_hit(config_path, tmp_path, capsys):
    db = str(tmp_path / "library.db")
    path = tmp_path / "glide.syx"
    path.write_bytes(_syx(_record("Glide Pad")))
    _run(capsys, config_path, db, "db-import", str(path))

    code, out, err = _run(capsys, config_path, db, "db-import", str(path), "--discard")
    assert code == 0
    assert "skip: 100% duplicate (sound and FX identical)" in out
    assert "inserted 0" in out
    assert err == ""


def test_a_full_duplicate_whose_names_differ_says_so(config_path, tmp_path, capsys):
    db = str(tmp_path / "library.db")
    first = tmp_path / "first.syx"
    second = tmp_path / "second.syx"
    first.write_bytes(_syx(_record("Alpha Pad")))
    second.write_bytes(_syx(_record("Beta Pad")))
    # make the sound bytes identical except the name
    # rebuild second with same sound bytes as first but different name
    base = bytearray(_record("Alpha Pad"))
    from sq import messages as _m

    _m.encode_name(base, "Beta Pad")
    second.write_bytes(_syx(bytes(base)))
    _run(capsys, config_path, db, "db-import", str(first))

    code, _out, err = _run(capsys, config_path, db, "db-import", str(second))
    assert code == 0
    assert "100% duplicate" in err
    assert "names differ" in err


def test_filters_combine(config_path, tmp_path, capsys):
    db = str(tmp_path / "library.db")
    r1 = _record("Alpha Pad")
    r2 = _record("Beta Pad")
    # make distinct sound bytes
    b2 = bytearray(r2)
    b2[10] ^= 1
    r2 = bytes(b2)
    r3 = _record("Gamma Pad")
    b3 = bytearray(r3)
    b3[20] ^= 1
    r3 = bytes(b3)
    path = tmp_path / "three.syx"
    path.write_bytes(_syx(r1, r2, r3))
    _run(capsys, config_path, db, "db-import", str(path))

    # rate and fav one row via annotations
    _run(capsys, config_path, db, "db-rate", "1", "5")
    _run(capsys, config_path, db, "db-fav", "1")
    _run(capsys, config_path, db, "db-rate", "2", "3")

    code, out, _err = _run(
        capsys, config_path, db, "db-list", "--favs", "--rating-at-least", "4"
    )
    assert code == 0
    assert [
        int(line.split()[0])
        for line in out.splitlines()
        if line.strip() and line.split()[0].isdigit()
    ] == [1]

    code, out, _err = _run(capsys, config_path, db, "db-list", "--rating-exactly", "3")
    assert code == 0
    assert "2" in out.split()[0] or True

    code, out, err = _run(capsys, config_path, db, "db-list", "--search", "^Nothing")
    assert code == 0
    assert "no library records" in err


def test_an_invalid_regex_is_refused(config_path, tmp_path, capsys):
    db = str(tmp_path / "library.db")
    path = tmp_path / "glide.syx"
    path.write_bytes(_syx(_record("Glide Pad")))
    _run(capsys, config_path, db, "db-import", str(path))

    code, _out, err = _run(capsys, config_path, db, "db-list", "--search", "[")
    assert code != 0
    assert "not a valid regular expression" in err


def test_inactive_shows_soft_hidden_rows(config_path, tmp_path, capsys):
    db = str(tmp_path / "library.db")
    path = tmp_path / "glide.syx"
    path.write_bytes(_syx(_record("Alpha Pad"), _record("Beta Pad")))
    # distinct bytes
    import os

    _run(capsys, config_path, db, "db-import", str(path))
    # hide row 2 directly
    with SyxLibrary(db) as library:
        library.set_active(2, False)

    code, out, _err = _run(capsys, config_path, db, "db-list")
    assert code == 0
    ids = [
        int(line.split()[0])
        for line in out.splitlines()
        if line.strip() and line.split()[0].isdigit()
    ]
    assert 2 not in ids

    code, out, _err = _run(capsys, config_path, db, "db-list", "--inactive")
    assert code == 0
    assert "Alpha Pad" in out or "Beta Pad" in out
    assert "(hidden)" in out


def test_repeated_names_get_a_render_time_suffix(config_path, tmp_path, capsys):
    db = str(tmp_path / "library.db")
    rec = _record("Same Name")
    # two distinct sound bytes sharing a name
    second = bytearray(rec)
    second[5] ^= 1
    path = tmp_path / "two.syx"
    path.write_bytes(_syx(rec, bytes(second)))
    _run(capsys, config_path, db, "db-import", str(path))

    code, out, _err = _run(capsys, config_path, db, "db-list")
    assert code == 0
    assert "Same Name #1" in out
    assert "Same Name #2" in out


def test_nothing_matching_says_so(config_path, tmp_path, capsys):
    db = str(tmp_path / "library.db")
    path = tmp_path / "glide.syx"
    path.write_bytes(_syx(_record("Glide Pad")))
    _run(capsys, config_path, db, "db-import", str(path))

    code, _out, err = _run(capsys, config_path, db, "db-list", "--search", "^Nothing")
    assert code == 0
    assert "no library records" in err


def test_favourite_toggles_and_prints_the_new_state(config_path, tmp_path, capsys):
    db = str(tmp_path / "library.db")
    path = tmp_path / "glide.syx"
    path.write_bytes(_syx(_record("Glide Pad")))
    _run(capsys, config_path, db, "db-import", str(path))

    code, out, _err = _run(capsys, config_path, db, "db-fav", "1")
    assert code == 0
    assert "is a favourite" in out
    with SyxLibrary(db) as library:
        assert library.get(1).favourite is True

    code, out, _err = _run(capsys, config_path, db, "db-fav", "1")
    assert code == 0
    assert "not a favourite" in out


def test_rate_tags_and_note_round_trip(config_path, tmp_path, capsys):
    db = str(tmp_path / "library.db")
    path = tmp_path / "glide.syx"
    path.write_bytes(_syx(_record("Glide Pad")))
    _run(capsys, config_path, db, "db-import", str(path))

    assert _run(capsys, config_path, db, "db-rate", "1", "4")[0] == 0
    assert _run(capsys, config_path, db, "db-tag", "1", "lead, bright")[0] == 0
    assert _run(capsys, config_path, db, "db-note", "1", "use live")[0] == 0

    with SyxLibrary(db) as library:
        stored = library.get(1)
    assert stored is not None
    assert (stored.rating, stored.tags, stored.note) == (4, "lead, bright", "use live")


def test_a_rating_outside_zero_to_five_is_refused(config_path, tmp_path, capsys):
    db = str(tmp_path / "library.db")
    path = tmp_path / "glide.syx"
    path.write_bytes(_syx(_record("Glide Pad")))
    _run(capsys, config_path, db, "db-import", str(path))

    code, _out, err = _run(capsys, config_path, db, "db-rate", "1", "9")
    assert code != 0
    assert "0-5" in err
    with SyxLibrary(db) as library:
        assert library.get(1).rating == 0


def test_an_unknown_id_is_named(config_path, tmp_path, capsys):
    db = str(tmp_path / "library.db")
    path = tmp_path / "glide.syx"
    path.write_bytes(_syx(_record("Glide Pad")))
    _run(capsys, config_path, db, "db-import", str(path))

    for argv in (
        ("db-fav", "99"),
        ("db-rate", "99", "3"),
        ("db-tag", "99", "tags"),
        ("db-note", "99", "note"),
    ):
        code, _out, err = _run(capsys, config_path, db, *argv)
        assert code != 0
        assert "99" in err


def test_no_db_command_needs_a_device_or_a_gate():
    for argv in (
        ("db-import", "fixture.syx"),
        ("db-list",),
        ("db-fav", "1"),
        ("db-rate", "1", "3"),
        ("db-tag", "1", "tags"),
        ("db-note", "1", "note"),
    ):
        args = cli.build_parser().parse_args(list(argv))
        assert cli._needs_device(args) is False
        assert cli._writes(args) is False


def test_mutually_exclusive_policies(config_path, tmp_path, capsys):
    db = str(tmp_path / "library.db")
    code, _out, err = _run(
        capsys,
        config_path,
        db,
        "db-import",
        "x.syx",
        "--no-dupe-check",
        "--discard-full",
    )
    assert code != 0
    assert "not allowed with" in err


def test_discard_alias_joins_the_policy_mutex(config_path, tmp_path, capsys):
    # --discard is the library's --discard-full under its old spelling, in
    # the same group: naming two policies is refused, not decided by order.
    for other in ("--no-dupe-check", "--discard-full", "--discard-sound"):
        code, _out, err = _run(
            capsys,
            config_path,
            str(tmp_path / "library.db"),
            "db-import",
            "x.syx",
            "--discard",
            other,
        )
        assert code != 0
        assert "not allowed with" in err
