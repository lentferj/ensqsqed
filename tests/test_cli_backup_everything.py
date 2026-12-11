# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.
#

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Dict, List, Optional, Tuple

import pytest

from ensqsqed import cli
from sq import bridge as b
from sq import dumps, preset_labels
from sq import messages as m
from sq import presets as p

FIXTURES = Path(__file__).parent / "fixtures"
SINGLE = (FIXTURES / "single_seq_default.bin").read_bytes()
ALL = (FIXTURES / "all_seq.bin").read_bytes()
ALL_ALERT = b.PresetAlert(
    command=m.CommandType.ALL_SEQUENCE_ALERT, size=0x10D4, count=80
)


class FakeDevice:
    def __init__(self, channel: int = 0) -> None:
        self.channel = channel
        self.sent: List[Tuple[bytes, bytes]] = []
        self.refuse = False
        self.verified = True
        self.mismatch: Optional[Tuple[int, ...]] = None
        self.kept_offsets: Tuple[int, ...] = ()
        self.closed = False
        self.read_everything_calls = 0
        self.backup_sounds_calls: List[str] = []
        self.backup_presets_calls: List[str] = []
        self.sound_data: Dict[str, bytes] = {}
        self.preset_data: Dict[str, bytes] = {}

    def read_current_preset(self) -> b.CurrentPreset:
        blob, raw = p.split_single_dump(SINGLE)
        return b.CurrentPreset(seq_blob=blob, preset_raw=raw)

    def read_everything(self, *, timeout=None) -> object:
        self.read_everything_calls += 1
        return self._everything

    def backup_sounds(self, group: str) -> bytes:
        self.backup_sounds_calls.append(group)
        if group in self.sound_data:
            return self.sound_data[group]
        if group == "INT":
            raise AssertionError("backup_sounds called for INT")
        raise RuntimeError(f"card boom {group}")

    def backup_presets(self, group: str) -> bytes:
        self.backup_presets_calls.append(group)
        if group in self.preset_data:
            return self.preset_data[group]
        if group == "INT":
            raise AssertionError("backup_presets called for INT")
        raise RuntimeError(f"card boom {group}")

    def send_preset(
        self, seq_blob: bytes, preset_raw: bytes, *, verify: bool = True
    ) -> b.PresetSent:
        if self.refuse:
            raise b.PresetRefused("refused")
        self.sent.append((seq_blob, preset_raw))
        if self.mismatch is not None:
            raise b.PresetMismatch(
                "mismatch",
                b.PresetSent(
                    acked=True,
                    verified=False,
                    diff_offsets=self.mismatch,
                    read_back=None,
                ),
            )
        return b.PresetSent(
            acked=True,
            verified=self.verified,
            diff_offsets=(),
            read_back=None,
            kept_preset_offsets=self.kept_offsets,
        )

    def close(self) -> None:
        self.closed = True


GROUP_IDS = ("INT", "CARDA", "CARDB")


def _group_sound_records(group: str) -> List[bytes]:
    """The 80 sound records of one group; each group has its own data."""
    seed = {"INT": 1, "CARDA": 2, "CARDB": 3}[group]
    return [bytes([(seed + number) % 256] * m.SOUND_BYTES) for number in range(80)]


def _give_group_data(device: FakeDevice) -> FakeDevice:
    """Give the fake per-group sound data and INT presets."""
    device.sound_data = {
        group: b"".join(_group_sound_records(group)) for group in GROUP_IDS
    }
    device.preset_data = {"INT": ALL}
    return device


@pytest.fixture
def sounds_frame():
    sounds = [bytes((i + j) % 256 for j in range(204)) for i in range(80)]
    decoded = b"".join(sounds)
    return m.frame(m.Function.ALL_SOUNDS_DUMP, m.to_nibbles(decoded), device=0), sounds


@pytest.fixture
def frames(sounds_frame):
    sounds_frame_bytes, _ = sounds_frame
    seq_data = ALL
    seq_frame = m.frame(m.Function.ALL_SEQUENCES_DUMP, m.to_nibbles(seq_data), device=0)
    alert = b.PresetAlert(
        command=m.CommandType.ALL_SEQUENCE_ALERT, size=0x10D4, count=80
    )
    alert_frame = m.frame(m.Function.COMMAND, alert.wire_payload(), device=0)
    return sounds_frame_bytes, alert_frame, seq_frame


def _make_stub(frames_tuple):
    sounds_frame, alert_frame, seq_frame = frames_tuple
    stub = SimpleNamespace()
    stub.sounds_wire = sounds_frame
    stub.presets_wire = alert_frame + seq_frame

    def wire():
        return sounds_frame + alert_frame + seq_frame

    stub.wire = wire
    return stub


@pytest.fixture
def device(monkeypatch, frames):
    fake = FakeDevice(channel=0)
    fake._everything = _make_stub(frames)
    monkeypatch.setattr(cli, "_connect", lambda *args, **kwargs: fake)
    return fake


def test_backup_everything_syx(tmp_path, device, capsys):
    out = tmp_path / "everything.syx"
    rc = cli.main(["backup", "--groups", "ALL", "--content", "all", "--out", str(out)])
    assert rc == 0
    assert out.read_bytes() == device._everything.wire()
    # INT was not backed up via sounds/presets
    assert "INT" not in device.backup_sounds_calls
    assert "INT" not in device.backup_presets_calls


def test_backup_everything_midi(tmp_path, device, capsys):
    out = tmp_path / "everything.mid"
    rc = cli.main(
        [
            "backup",
            "--groups",
            "ALL",
            "--content",
            "all",
            "--out",
            str(out),
            "--format",
            "midi",
        ]
    )
    assert rc == 0
    data = out.read_bytes()
    assert data.startswith(b"MThd")
    assert b"MTrk" in data
    frames = dumps.sysex_from_smf(data)
    # The MIDI file must hold exactly the frames the .syx backup holds:
    # device._everything.wire() is what test_backup_everything_syx saves.
    assert frames == dumps.split_sysex(device._everything.wire())
    assert len(frames) == 3


def test_smf_round_trip_keeps_each_frame(sounds_frame):
    all_sounds, _ = sounds_frame
    small = m.frame(m.Function.ALL_SEQUENCES_DUMP, m.to_nibbles(b"\x01\x02\x03"))
    assert len(small) != len(all_sounds)
    assert len(all_sounds) == 32647
    frames = [small, all_sounds]
    assert dumps.sysex_from_smf(cli._smf_from_frames(frames)) == frames


def test_smf_all_sounds_reads_as_eighty_sounds(sounds_frame):
    all_sounds, _ = sounds_frame
    library = dumps.read_bytes(cli._smf_from_frames([all_sounds]), smf=True)
    assert len(library.sounds) == 80


def test_restore_noop(tmp_path, monkeypatch, capsys):
    blob, raw = p.split_single_dump(SINGLE)
    path = tmp_path / "preset.syx"
    path.write_bytes(cli.preset_wire(blob, raw, channel=0))

    fake = FakeDevice(channel=0)
    # read_current returns same as file
    fake.read_current_preset = lambda: b.CurrentPreset(seq_blob=blob, preset_raw=raw)
    monkeypatch.setattr(cli, "_connect", lambda *a, **k: fake)

    rc = cli.main(["restore", "--yes", str(path)])
    assert rc == 0
    assert fake.sent == []
    out = capsys.readouterr().out
    assert "nothing sent" in out


def test_restore_fx_only_difference_is_sent(tmp_path, monkeypatch, capsys):
    """A difference in the effect block is a real difference, not a no-op."""
    blob, raw = p.split_single_dump(SINGLE)
    candidate = bytearray(raw)
    candidate[160] ^= 1  # FX1 mix
    candidate_raw = bytes(candidate)
    path = tmp_path / "preset.syx"
    path.write_bytes(cli.preset_wire(blob, candidate_raw, channel=0))

    fake = FakeDevice(channel=0)
    fake.read_current_preset = lambda: b.CurrentPreset(seq_blob=blob, preset_raw=raw)
    monkeypatch.setattr(cli, "_connect", lambda *a, **k: fake)

    rc = cli.main(["restore", "--yes", str(path)])
    assert rc == 0
    assert fake.sent == [(blob, candidate_raw)]
    out = capsys.readouterr().out
    assert "already holds" not in out


def test_restore_sequence_only_difference_is_sent(tmp_path, monkeypatch, capsys):
    """A different sequence blob is a real difference, not a no-op."""
    blob, raw = p.split_single_dump(SINGLE)
    candidate_blob = bytearray(blob)
    candidate_blob[-1] ^= 1
    candidate_blob = bytes(candidate_blob)
    assert int.from_bytes(candidate_blob[:4], "big") == len(candidate_blob)
    path = tmp_path / "preset.syx"
    path.write_bytes(cli.preset_wire(candidate_blob, raw, channel=0))

    fake = FakeDevice(channel=0)
    fake.read_current_preset = lambda: b.CurrentPreset(seq_blob=blob, preset_raw=raw)
    monkeypatch.setattr(cli, "_connect", lambda *a, **k: fake)

    rc = cli.main(["restore", "--yes", str(path)])
    assert rc == 0
    assert fake.sent == [(candidate_blob, raw)]
    out = capsys.readouterr().out
    assert "already holds" not in out


@pytest.mark.parametrize("offset", [3, 41])
def test_restore_difference_only_in_a_unit_kept_byte_is_noop(
    tmp_path, monkeypatch, capsys, offset
):
    """The unit keeps its own name and per-track program bytes."""
    blob, raw = p.split_single_dump(SINGLE)
    candidate = bytearray(raw)
    candidate[offset] ^= 1
    path = tmp_path / "preset.syx"
    path.write_bytes(cli.preset_wire(blob, bytes(candidate), channel=0))

    fake = FakeDevice(channel=0)
    fake.read_current_preset = lambda: b.CurrentPreset(seq_blob=blob, preset_raw=raw)
    monkeypatch.setattr(cli, "_connect", lambda *a, **k: fake)

    rc = cli.main(["restore", "--yes", str(path)])
    assert rc == 0
    assert fake.sent == []
    out = capsys.readouterr().out
    assert "already holds the file in every byte a dump can write" in out
    assert "nothing sent" in out


def test_preset_already_held_needs_both_payloads_to_be_168_bytes():
    """A wrong length is "not held", so the send runs and the unit reports."""
    blob, raw = p.split_single_dump(SINGLE)
    current = b.CurrentPreset(seq_blob=blob, preset_raw=raw)
    assert cli.preset_already_held(current, cli.PresetFile(blob, raw, 0)) is True
    assert cli.preset_already_held(current, cli.PresetFile(blob, raw[:-1], 0)) is False


def test_restore_sends_and_reports_kept(tmp_path, monkeypatch, capsys):
    blob, raw = p.split_single_dump(SINGLE)
    candidate = bytearray(raw)
    candidate[34] ^= 1
    candidate_raw = bytes(candidate)
    path = tmp_path / "preset.syx"
    path.write_bytes(cli.preset_wire(blob, candidate_raw, channel=0))

    fake = FakeDevice(channel=0)
    fake.read_current_preset = lambda: b.CurrentPreset(seq_blob=blob, preset_raw=raw)
    fake.kept_offsets = (2, 3)
    monkeypatch.setattr(cli, "_connect", lambda *a, **k: fake)

    rc = cli.main(["restore", "--yes", str(path)])
    assert rc == 0
    assert len(fake.sent) == 1
    out = capsys.readouterr().out
    assert "offset(s) 2, 3" in out


def test_backup_writes_the_local_labels_next_to_the_dump(
    tmp_path, device, monkeypatch, capsys
):
    """The sidecar is copied for a presets/all backup, not for sounds."""
    source = tmp_path / "preset_labels.json"
    preset_labels.save({3: "BASS"}, str(source))
    monkeypatch.setattr(preset_labels, "default_path", lambda: str(source))
    out = tmp_path / "everything.syx"
    rc = cli.main(["backup", "--groups", "ALL", "--content", "all", "--out", str(out)])
    assert rc == 0
    labels = list(tmp_path.glob("preset_labels_*.json"))
    assert len(labels) == 1
    assert preset_labels.load(str(labels[0])) == {3: "BASS"}


def test_restore_reads_an_app_raw_sound_bank(tmp_path, monkeypatch, capsys):
    from ensqsqed.demo import DemoDevice

    sounds = [bytes([index]) * m.SOUND_BYTES for index in range(80)]
    path = tmp_path / "internal_sounds.bin"
    path.write_bytes(b"".join(sounds))
    demo = DemoDevice(channel=0)
    monkeypatch.setattr(cli, "_connect", lambda *a, **k: demo)
    rc = cli.main(["restore", "--yes", str(path)])
    assert rc == 0
    assert demo._banks["INT"][0] == sounds[0]
    assert demo._banks["INT"][79] == sounds[79]


def test_restore_a_labels_sidecar_without_the_unit(tmp_path, monkeypatch, capsys):
    """A .json restore is app-side only; it must not connect or touch the unit."""
    source = tmp_path / "labels.json"
    preset_labels.save({5: "PAD"}, str(source))
    target = tmp_path / "target.json"
    monkeypatch.setattr(preset_labels, "default_path", lambda: str(target))
    monkeypatch.setattr(
        cli,
        "_connect",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("connected")),
    )
    rc = cli.main(["restore", "--yes", str(source)])
    assert rc == 0
    assert preset_labels.load(str(target)) == {5: "PAD"}
    assert "unit is untouched" in capsys.readouterr().out


def test_backup_three_groups_sounds_write_one_file_per_group(tmp_path, device, capsys):
    _give_group_data(device)
    out = tmp_path / "banks.syx"
    rc = cli.main(
        [
            "backup",
            "--groups",
            "INT",
            "CARDA",
            "CARDB",
            "--content",
            "sounds",
            "--out",
            str(out),
        ]
    )
    assert rc == 0
    paths = {}
    for group in GROUP_IDS:
        path = tmp_path / f"banks_{group.lower()}_sounds.syx"
        assert path.exists()
        raw = path.read_bytes()
        frames = dumps.split_sysex(raw)
        assert len(frames) == 1
        library = dumps.read_bytes(raw)
        expected = dict(enumerate(_group_sound_records(group)))
        assert library.sounds == expected
        paths[group] = path
    # the --out path itself is left alone: no file is overwritten
    assert not out.exists()
    out_text = capsys.readouterr().out
    for group in GROUP_IDS:
        assert f"backed up {group} sounds to {paths[group]}" in out_text
    assert "backup complete: 3 success, 0 failed" in out_text


def test_backup_all_with_one_group_writes_sounds_and_presets(
    tmp_path, device, monkeypatch
):
    _give_group_data(device)
    # Without read_everything the backup takes the per-group path.
    monkeypatch.delattr(FakeDevice, "read_everything")
    source = tmp_path / "preset_labels.json"
    preset_labels.save({3: "BASS"}, str(source))
    monkeypatch.setattr(preset_labels, "default_path", lambda: str(source))
    out = tmp_path / "banks.syx"
    rc = cli.main(["backup", "--groups", "INT", "--content", "all", "--out", str(out)])
    assert rc == 0
    sound_file = tmp_path / "banks_int_sounds.syx"
    preset_file = tmp_path / "banks_int_presets.syx"
    assert sound_file.exists()
    assert preset_file.exists()
    # two distinct files; the --out path itself is not used
    assert not out.exists()
    frames = dumps.split_sysex(preset_file.read_bytes())
    assert len(frames) == 1
    # the sidecar is written once, next to the first output file, and
    # the sounds file still holds its data
    labels = list(tmp_path.glob("preset_labels_*.json"))
    assert len(labels) == 1
    assert preset_labels.load(str(labels[0])) == {3: "BASS"}
    assert labels[0] != sound_file
    library = dumps.read_bytes(sound_file.read_bytes())
    assert library.sounds == dict(enumerate(_group_sound_records("INT")))


def test_backup_single_group_single_kind_uses_out_path(tmp_path, device):
    _give_group_data(device)
    out = tmp_path / "only.syx"
    rc = cli.main(
        ["backup", "--groups", "INT", "--content", "sounds", "--out", str(out)]
    )
    assert rc == 0
    assert out.exists()
    raw = out.read_bytes()
    frames = dumps.split_sysex(raw)
    assert len(frames) == 1
    library = dumps.read_bytes(raw)
    expected = dict(enumerate(_group_sound_records("INT")))
    assert library.sounds == expected
    # nothing else was written next to it
    assert sorted(p.name for p in tmp_path.iterdir()) == ["only.syx"]


def test_backup_midi_relative_out_inserts_group_and_kind(tmp_path, device, monkeypatch):
    _give_group_data(device)
    monkeypatch.chdir(tmp_path)
    rc = cli.main(
        [
            "backup",
            "--groups",
            "INT",
            "CARDA",
            "--content",
            "sounds",
            "--format",
            "midi",
            "--out",
            "banks.syx",
        ]
    )
    assert rc == 0
    for group in ("INT", "CARDA"):
        path = tmp_path / f"banks_{group.lower()}_sounds.mid"
        assert path.exists()
        assert path.read_bytes().startswith(b"MThd")
    assert not (tmp_path / "banks.syx").exists()


def test_backup_single_group_single_kind_midi_out_ends_with_mid(tmp_path, device):
    _give_group_data(device)
    out = tmp_path / "only.syx"
    rc = cli.main(
        [
            "backup",
            "--groups",
            "INT",
            "--content",
            "sounds",
            "--format",
            "midi",
            "--out",
            str(out),
        ]
    )
    assert rc == 0
    assert not out.exists()
    assert (tmp_path / "only.mid").exists()


def _bank_file(tmp_path: Path, name: str = "internal_sounds.bin") -> Path:
    sounds = [bytes([index]) * m.SOUND_BYTES for index in range(80)]
    path = tmp_path / name
    path.write_bytes(b"".join(sounds))
    return path


class RestoreFakeDevice:
    def __init__(self, result: b.SoundBankWrite) -> None:
        self.channel = 0
        self.result = result
        self.sent_bank = None

    def read_internal_bank(self) -> Dict[int, bytes]:
        return {index: bytes([0]) * m.SOUND_BYTES for index in range(80)}

    def send_sound_bank(self, group: str, bank: Dict[int, bytes]) -> b.SoundBankWrite:
        self.sent_bank = (group, bank)
        return self.result

    def close(self) -> None:
        pass


def test_restore_sound_bank_fails_when_verified_false_with_diff_slots(
    tmp_path, monkeypatch, capsys
):
    path = _bank_file(tmp_path)
    fake = RestoreFakeDevice(
        b.SoundBankWrite(
            group="INT",
            slots_written=tuple(range(80)),
            verified=False,
            diff_slots=(0, 1, 2),
            read_back={},
        )
    )
    monkeypatch.setattr(cli, "_connect", lambda *a, **k: fake)

    with pytest.raises(SystemExit) as exc:
        cli.main(["restore", "--yes", str(path)])

    msg = str(exc.value)
    assert "did not" in msg
    assert "differing slot" in msg
    assert "00, 01, 02" in msg
    out = capsys.readouterr().out
    assert "press SAVE SOUND" not in out


def test_restore_sound_bank_succeeds_when_verified(tmp_path, monkeypatch, capsys):
    path = _bank_file(tmp_path)
    fake = RestoreFakeDevice(
        b.SoundBankWrite(
            group="INT",
            slots_written=tuple(range(80)),
            verified=True,
            diff_slots=(),
            read_back={},
        )
    )
    monkeypatch.setattr(cli, "_connect", lambda *a, **k: fake)

    rc = cli.main(["restore", "--yes", str(path)])

    assert rc == 0
    assert fake.sent_bank[0] == "INT"
    out = capsys.readouterr().out
    assert "press SAVE SOUND" in out


def test_restore_sound_bank_fails_when_unverified_even_without_diff_slots(
    tmp_path, monkeypatch, capsys
):
    path = _bank_file(tmp_path)
    fake = RestoreFakeDevice(
        b.SoundBankWrite(
            group="INT",
            slots_written=tuple(range(80)),
            verified=False,
            diff_slots=(),
            read_back={},
        )
    )
    monkeypatch.setattr(cli, "_connect", lambda *a, **k: fake)

    with pytest.raises(SystemExit) as exc:
        cli.main(["restore", "--yes", str(path)])

    assert "did not" in str(exc.value)
    out = capsys.readouterr().out
    assert "press SAVE SOUND" not in out
