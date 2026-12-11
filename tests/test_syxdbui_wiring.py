# SPDX-License-Identifier: GPL-2.0-or-later
# SPDX-FileCopyrightText: Copyright (C) 2026  ensqsqed contributors
#
# This file is part of ensqsqed.

"""Wiring tests for the shared sysex library screen construction."""

from __future__ import annotations

import threading
from pathlib import Path

from ensqsqed.demo import DemoDevice
from ensqsqed.gate import EditGate
from ensqsqed.syxdblib import EnsCaptureSource, EnsPreviewer, EnsSender
from ensqsqed.syxdbui import build_library_screen
from sq import config as cfg
from sq import messages as m
from sq import syxdb as sq_syxdb
from vinsynlib.ui.library import LibraryScreen
from vinsynlib.ui.work import BusyGate


class FakeFavorites:
    def __init__(self) -> None:
        self.store: dict[tuple[str, int], object] = {}

    def get(self, bank_id: str, number: int):
        return self.store.get((bank_id, number))


class FakeApp:
    def __init__(
        self,
        *,
        device=None,
        library=None,
        favorites=None,
        config_path=None,
    ) -> None:
        self.device = device
        self.library = library
        self.favorites = favorites
        self._config_path = config_path
        self._write_gate = EditGate(armed=True)
        self._exchange = threading.Lock()
        self._busy_gate = BusyGate()
        self._busy_flag = False
        self._import_folder = None
        self.screen = None
        self._pushed: list[tuple[object, object]] = []

    @property
    def _gate(self):
        return self._write_gate

    @property
    def _busy(self):
        return self._busy_flag

    def push_screen(self, screen, callback=None):
        self._pushed.append((screen, callback))

    def library_send(self, screen, writes, *, store_permanently=False):
        self._last_send = (screen, writes, store_permanently)

    def library_open_single_import(self, screen, records, *, store_permanently=False):
        self._last_single = (screen, records, store_permanently)


def _make_store(tmp_path: Path) -> sq_syxdb.SyxLibrary:
    path = tmp_path / "library.db"
    store = sq_syxdb.SyxLibrary(str(path))
    from sq import messages as m

    data = bytearray(m.SOUND_BYTES)
    m.encode_name(data, "Alpha Sound")
    store.insert_record(
        bytes(data),
        source_kind="syx",
        source_path="invented.syx",
        source_slot=0,
        source_label="test",
    )
    return store


def test_build_library_screen_returns_shared_screen(tmp_path):
    store = _make_store(tmp_path)
    app = FakeApp(
        device=DemoDevice(), library=store, config_path=str(tmp_path / "cfg.toml")
    )
    screen = build_library_screen(app)
    assert isinstance(screen, LibraryScreen)
    store.close()


def test_build_library_screen_uses_app_library_path(tmp_path):
    store = _make_store(tmp_path)
    db_path = str(tmp_path / "library.db")
    store.close()
    app = FakeApp(
        device=DemoDevice(), library=db_path, config_path=str(tmp_path / "cfg.toml")
    )
    screen = build_library_screen(app)
    assert isinstance(screen, LibraryScreen)
    assert screen._library.count() == 1
    screen._library.close()


def test_build_library_screen_coerces_path_into_bound_store(tmp_path):
    db_path = str(tmp_path / "library.db")
    app = FakeApp(
        device=DemoDevice(), library=db_path, config_path=str(tmp_path / "cfg.toml")
    )
    screen = build_library_screen(app)
    # The path is opened through this app's store, so the store carries
    # this instrument's codec and the shared screen's own path
    # coercion -- which opens without a codec -- is not the store.
    assert isinstance(screen._library, sq_syxdb.SyxLibrary)
    before = screen._library.count()
    data = bytearray(m.SOUND_BYTES)
    m.encode_name(data, "Injected Sound")
    screen._library.insert_record(
        bytes(data),
        source_kind="syx",
        source_path="invented.syx",
        source_slot=0,
        source_label="test",
    )
    assert screen._library.count() == before + 1
    screen._library.close()


def test_build_library_screen_none_library_uses_bound_default(tmp_path, monkeypatch):
    opened = {}
    real = sq_syxdb.SyxLibrary

    def fake_library(path=None):
        opened["path"] = path
        # Use a tmp path to avoid touching real user file.
        return real(str(tmp_path / "default.db"))

    monkeypatch.setattr("ensqsqed.syxdbui.sq_syxdb.SyxLibrary", fake_library)
    app = FakeApp(
        device=DemoDevice(), library=None, config_path=str(tmp_path / "cfg.toml")
    )
    screen = build_library_screen(app)
    assert isinstance(screen, LibraryScreen)
    assert "path" in opened
    screen._library.close()


def test_build_library_screen_wires_adapters(tmp_path):
    store = _make_store(tmp_path)
    favorites = FakeFavorites()
    app = FakeApp(
        device=DemoDevice(),
        library=store,
        favorites=favorites,
        config_path=str(tmp_path / "cfg.toml"),
    )
    screen = build_library_screen(app)
    assert isinstance(screen._capture_source, EnsCaptureSource)
    assert isinstance(screen._previewer, EnsPreviewer)
    assert screen._send_handler.__self__.__class__ is EnsSender
    assert screen._send_handler.__func__ is EnsSender.send
    assert screen._write_gate is app._write_gate
    store.close()


class FakeStageScreen:
    def __init__(self) -> None:
        self.calls = []

    def stage_import(self, rows=None, *, error=None):
        self.calls.append({"rows": rows, "error": error})


class FakeAnnotation:
    def __init__(self, favourite=False, rating=0, tags="", note=""):
        self.favourite = favourite
        self.rating = rating
        self.tags = tags
        self.note = note


class FakeSound:
    def __init__(self, name, raw, index, annotation=None):
        self.name = name
        self.raw = raw
        self.index = index
        self.annotation = annotation


class FakeImported:
    def __init__(self, path, sounds, kinds=None, label=None):
        self.path = path
        self.sounds = sounds
        self.kinds = kinds or ["syx"]
        self.label = label


def test_import_source_push_based_and_stages_rows(tmp_path, monkeypatch):
    from ensqsqed.file_picker import FilePickerScreen
    from sq import messages as m
    from vinsynlib.ui.library import SourceRow

    store = _make_store(tmp_path)
    app = FakeApp(
        device=DemoDevice(), library=store, config_path=str(tmp_path / "cfg.toml")
    )
    screen = build_library_screen(app)

    result = screen._import_source()
    assert result is None
    assert len(app._pushed) == 1
    picker, callback = app._pushed[0]
    assert isinstance(picker, FilePickerScreen)

    raw = bytearray(m.SOUND_BYTES)
    m.encode_name(raw, "Picked Sound")
    raw = bytes(raw)
    imported = FakeImported(
        path=str(tmp_path / "invented.syx"),
        sounds=[
            FakeSound("Picked Sound", raw, 7, FakeAnnotation(True, 4, "lead", "memo"))
        ],
        kinds=["syx"],
        label="invented.syx",
    )
    monkeypatch.setattr("ensqsqed.syxdbui.sq_importer.read_import", lambda p: imported)

    stage = FakeStageScreen()
    app.screen = stage
    callback(str(tmp_path / "invented.syx"))

    assert len(stage.calls) == 1
    rows = stage.calls[0]["rows"]
    assert stage.calls[0]["error"] is None
    assert isinstance(rows, list)
    assert len(rows) == 1
    row = rows[0]
    assert isinstance(row, SourceRow)
    assert row.source_path == str(tmp_path / "invented.syx")
    assert row.source_kind == "syx"
    assert row.source_label == "invented.syx"
    assert row.slot == 7
    assert row.favourite is True
    assert row.rating == 4
    assert row.tags == "lead"
    assert row.note == "memo"
    assert row.name == "Picked Sound"
    assert row.record == raw
    store.close()


def test_import_source_dismissed_picker_stages_empty(tmp_path):
    store = _make_store(tmp_path)
    app = FakeApp(
        device=DemoDevice(), library=store, config_path=str(tmp_path / "cfg.toml")
    )
    screen = build_library_screen(app)
    screen._import_source()
    _, callback = app._pushed[0]
    stage = FakeStageScreen()
    app.screen = stage
    callback(None)
    assert stage.calls == [{"rows": None, "error": None}]
    store.close()


def test_import_source_read_error_stages_error(tmp_path, monkeypatch):
    store = _make_store(tmp_path)
    app = FakeApp(
        device=DemoDevice(), library=store, config_path=str(tmp_path / "cfg.toml")
    )
    screen = build_library_screen(app)
    screen._import_source()
    _, callback = app._pushed[0]

    def boom(path):
        raise ValueError("bad file")

    monkeypatch.setattr("ensqsqed.syxdbui.sq_importer.read_import", boom)
    stage = FakeStageScreen()
    app.screen = stage
    callback(str(tmp_path / "bad.syx"))
    assert len(stage.calls) == 1
    assert stage.calls[0]["rows"] is None
    assert stage.calls[0]["error"] is not None
    assert str(tmp_path / "bad.syx") in stage.calls[0]["error"]
    assert "bad file" in stage.calls[0]["error"]
    store.close()


def test_import_source_no_crash_when_not_library_screen(tmp_path, monkeypatch):
    store = _make_store(tmp_path)
    app = FakeApp(
        device=DemoDevice(), library=store, config_path=str(tmp_path / "cfg.toml")
    )
    screen = build_library_screen(app)

    # Dismissed picker with no screen.
    screen._import_source()
    _, callback = app._pushed[0]
    app.screen = None
    callback(None)  # must not crash

    # Dismissed picker with a screen lacking stage_import.
    screen._import_source()
    _, callback = app._pushed[1]
    app.screen = object()
    callback(None)  # must not crash

    # Read error with non-library screen.
    screen._import_source()
    _, callback = app._pushed[2]
    monkeypatch.setattr(
        "ensqsqed.syxdbui.sq_importer.read_import",
        lambda p: (_ for _ in ()).throw(ValueError("bad")),
    )
    app.screen = object()
    callback(str(tmp_path / "bad.syx"))  # must not crash
    store.close()


def test_row_note_returns_digest_prefixes_for_stored_row(tmp_path):
    store = _make_store(tmp_path)
    app = FakeApp(
        device=DemoDevice(), library=store, config_path=str(tmp_path / "cfg.toml")
    )
    screen = build_library_screen(app)
    row = store.list_records()[0]
    note = screen._row_note(row)
    assert note == f"sound {row.sound_digest[:16]} · full {row.full_digest[:16]}"
    store.close()


def test_legacy_toggle_keys_migrate_once(tmp_path):
    store = _make_store(tmp_path)
    cfg_path = str(tmp_path / "config.toml")
    settings = cfg.settings()
    settings.save_ui_state("library_autopreview", True, cfg_path)
    settings.save_ui_state("library_autoplay", False, cfg_path)

    app = FakeApp(device=DemoDevice(), library=store, config_path=cfg_path)
    build_library_screen(app)

    assert settings.load_ui_bool("library.autopreview", cfg_path) is True
    assert settings.load_ui_bool("library.autoplay", cfg_path) is False
    # Old keys stay.
    assert settings.load_ui_bool("library_autopreview", cfg_path) is True
    assert settings.load_ui_bool("library_autoplay", cfg_path) is False

    # Second build is a no-op - change old keys, new keys must not change.
    settings.save_ui_state("library_autopreview", False, cfg_path)
    settings.save_ui_state("library_autoplay", True, cfg_path)
    build_library_screen(app)
    assert settings.load_ui_bool("library.autopreview", cfg_path) is True
    assert settings.load_ui_bool("library.autoplay", cfg_path) is False
    store.close()


def test_categories_save_scalar_and_followup_save_succeeds(tmp_path):
    import tomllib

    cfg_path = str(tmp_path / "config.toml")
    cfg.save_ui_state(path=cfg_path, categories=["Bass", "Lead"])

    data = tomllib.loads(Path(cfg_path).read_text(encoding="utf-8"))
    assert isinstance(data["categories"], str)

    # A following save must succeed even though categories were present.
    cfg.save_ui_state(path=cfg_path, library_autoplay=True)
    loaded = cfg.load_ui_state(cfg_path)
    assert loaded["categories"] == ["Bass", "Lead"]
    assert loaded["library_autoplay"] is True


def test_save_ui_state_keeps_a_quoted_dotted_library_key(tmp_path):
    # The shared library screen writes namespaced keys ("library.autoplay")
    # quoted. A whole-file rewrite that dropped the quoting would make TOML
    # read the key as a table: the toggle loads as nothing and the next
    # save is refused for holding tables. Both writers stay in the file.
    import tomllib

    cfg_path = str(tmp_path / "config.toml")
    cfg.settings().save_ui_state("library.autoplay", True, cfg_path)

    cfg.save_ui_state(cfg_path, slot_cursor=1)
    assert cfg.settings().load_ui_bool("library.autoplay", cfg_path) is True
    assert cfg.load_ui_state(cfg_path)["slot_cursor"] == 1

    cfg.save_ui_state(cfg_path, slot_cursor=2)
    assert cfg.settings().load_ui_bool("library.autoplay", cfg_path) is True
    assert cfg.load_ui_state(cfg_path)["slot_cursor"] == 2

    data = tomllib.loads(Path(cfg_path).read_text(encoding="utf-8"))
    assert data["library.autoplay"] is True
    assert "library" not in data


def _seed_dotted_autoplay(tmp_path):
    cfg_path = str(tmp_path / "config.toml")
    cfg.settings().save_ui_state("library.autoplay", True, cfg_path)
    cfg.save_ui_state(cfg_path, slot_cursor=1)
    return cfg_path


def _assert_dotted_autoplay_survived(cfg_path):
    import tomllib

    assert cfg.settings().load_ui_bool("library.autoplay", cfg_path) is True
    data = tomllib.loads(Path(cfg_path).read_text(encoding="utf-8"))
    assert data["library.autoplay"] is True
    assert "library" not in data
    # The next ui-state save must not be refused for holding tables.
    cfg.save_ui_state(cfg_path, slot_cursor=2)
    assert cfg.settings().load_ui_bool("library.autoplay", cfg_path) is True
    assert cfg.load_ui_state(cfg_path)["slot_cursor"] == 2


def test_save_channel_keeps_a_quoted_dotted_library_key(tmp_path):
    cfg_path = _seed_dotted_autoplay(tmp_path)

    cfg.save_channel(10, cfg_path)

    _assert_dotted_autoplay_survived(cfg_path)
    assert cfg.load_channel(cfg_path) == 10


def test_save_last_port_keeps_a_quoted_dotted_library_key(tmp_path):
    cfg_path = _seed_dotted_autoplay(tmp_path)

    cfg.save_last_port("Some Port", cfg_path)

    _assert_dotted_autoplay_survived(cfg_path)
    assert cfg.load_last_port(cfg_path) == "Some Port"


def test_save_last_recv_port_keeps_a_quoted_dotted_library_key(tmp_path):
    cfg_path = _seed_dotted_autoplay(tmp_path)

    cfg.save_last_recv_port("Some Input Port", cfg_path)

    _assert_dotted_autoplay_survived(cfg_path)
    assert cfg.load_last_recv_port(cfg_path) == "Some Input Port"


def test_save_ports_keeps_a_quoted_dotted_library_key(tmp_path):
    cfg_path = _seed_dotted_autoplay(tmp_path)

    cfg.save_ports("Out Port", "In Port", cfg_path)

    _assert_dotted_autoplay_survived(cfg_path)
    assert cfg.load_port_pair(cfg_path) == ("Out Port", "In Port")


def test_save_device_id_keeps_a_quoted_dotted_library_key(tmp_path):
    cfg_path = _seed_dotted_autoplay(tmp_path)

    cfg.save_device_id(12, cfg_path)

    _assert_dotted_autoplay_survived(cfg_path)
    assert cfg.load_device_id(cfg_path) == 12


def test_bare_dotted_library_key_is_repaired_by_save_channel(tmp_path):
    import tomllib

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        "# ensqsqed local config - gitignored, safe to delete.\n"
        "library.autoplay = true\n"
        "library.autopreview = false\n",
        encoding="utf-8",
    )

    cfg.save_channel(10, str(cfg_path))

    assert cfg.settings().load_ui_bool("library.autoplay", str(cfg_path)) is True
    assert cfg.settings().load_ui_bool("library.autopreview", str(cfg_path)) is False
    data = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    assert data["library.autoplay"] is True
    assert data["library.autopreview"] is False
    assert "library" not in data

    # The repaired file is writable again: this save is not refused.
    cfg.save_ui_state(str(cfg_path), slot_cursor=2)
    assert cfg.settings().load_ui_bool("library.autoplay", str(cfg_path)) is True
    assert cfg.load_ui_state(str(cfg_path))["slot_cursor"] == 2


def test_save_ui_state_without_path_writes_the_settings_file(tmp_path, monkeypatch):
    # Settings.update(path=None) writes default_path, while
    # Settings.save_ui_state(path=None) writes a ui-state file beside it;
    # the wrapper must keep the former file, so it names the settings path.
    target = tmp_path / "config.toml"
    monkeypatch.setattr(cfg._settings, "default_path", str(target))

    cfg.save_ui_state(slot_cursor=3)
    loaded = cfg.load_ui_state()
    assert loaded["slot_cursor"] == 3
    assert not (tmp_path / "ui-state.toml").exists()


def test_legacy_toml_list_categories_loads_as_list(tmp_path):
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        "# ensqsqed local config - gitignored, safe to delete.\n"
        'categories = ["Bass", "Lead"]\n',
        encoding="utf-8",
    )
    loaded = cfg.load_ui_state(str(cfg_path))
    assert loaded["categories"] == ["Bass", "Lead"]
    # Migration makes the file writable again; toggles must persist.
    cfg.save_ui_state(path=str(cfg_path), library_autoplay=True)
    loaded2 = cfg.load_ui_state(str(cfg_path))
    assert loaded2["categories"] == ["Bass", "Lead"]
    assert loaded2["library_autoplay"] is True


def test_legacy_categories_migrate_on_the_default_path(tmp_path, monkeypatch):
    # load_ui_state() with no path migrates through the module's settings;
    # the default-path fallback must read Settings.default_path, not a
    # `path` attribute Settings does not have, or the migration raises
    # AttributeError before the file is rewritten.
    from vinsynlib.config import Settings

    default_path = tmp_path / "config.toml"
    default_path.write_text('categories = ["Bass"]\n', encoding="utf-8")
    monkeypatch.setattr(cfg, "_settings", Settings("ensqsqed", str(default_path)))

    loaded = cfg.load_ui_state()
    assert loaded["categories"] == ["Bass"]

    import json
    import tomllib

    data = tomllib.loads(default_path.read_text(encoding="utf-8"))
    assert isinstance(data["categories"], str)
    assert json.loads(data["categories"]) == ["Bass"]


def test_legacy_categories_migration_is_targeted(tmp_path):
    # Only the categories value is replaced: comments, scalar neighbours,
    # unknown tables and their non-scalar values must survive byte for
    # byte, because the old whole-file rewrite would have dropped them.
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        "# leading comment\n"
        "channel = 5  # which channel\n"
        'categories = ["Bass", "Lead"]  # categories\n'
        "\n"
        "[unknown]\n"
        'keep = ["this", "table"]\n',
        encoding="utf-8",
    )
    loaded = cfg.load_ui_state(str(cfg_path))
    assert loaded["categories"] == ["Bass", "Lead"]

    text = cfg_path.read_text(encoding="utf-8")
    assert "# leading comment" in text
    assert "channel = 5  # which channel" in text
    assert "# categories" in text
    assert "[unknown]" in text
    assert 'keep = ["this", "table"]' in text

    # The scalar form still round-trips through the loader.
    assert cfg.load_ui_state(str(cfg_path))["categories"] == ["Bass", "Lead"]


def test_legacy_categories_migration_scans_strings_not_brackets(tmp_path):
    # A bracket inside a quoted category is part of the value, not the
    # array's end: the scan must not truncate the file mid-list.
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        'categories = ["Bass [A]", "Lead] x", "O\'Neil"]\nchannel = 2\n',
        encoding="utf-8",
    )
    loaded = cfg.load_ui_state(str(cfg_path))
    assert loaded["categories"] == ["Bass [A]", "Lead] x", "O'Neil"]
    assert "channel = 2" in cfg_path.read_text(encoding="utf-8")


def test_legacy_categories_migration_survives_a_multiline_array(tmp_path):
    # A multi-line value whose continuation line opens a nested array is
    # array content, not a table header: the categories assignment after
    # it must still be found and replaced, with the value untouched.
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        'other = [\n  ["nested", "deep"],\n]\ncategories = ["Bass", "Lead"]\n',
        encoding="utf-8",
    )
    loaded = cfg.load_ui_state(str(cfg_path))
    assert loaded["categories"] == ["Bass", "Lead"]

    text = cfg_path.read_text(encoding="utf-8")
    assert 'other = [\n  ["nested", "deep"],\n]' in text
    assert '["nested", "deep"]' in text

    import json
    import tomllib

    data = tomllib.loads(text)
    assert json.loads(data["categories"]) == ["Bass", "Lead"]


def test_legacy_categories_migration_stops_at_a_real_table(tmp_path):
    # A genuine section header still ends the top-level region: a nested
    # categories under it is not the setting the migration rewrites, and
    # the top-level one above it is found rather than shadowed.
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        'categories = ["Top"]\n\n[section]\ncategories = ["Nested"]\n',
        encoding="utf-8",
    )
    loaded = cfg.load_ui_state(str(cfg_path))
    assert loaded["categories"] == ["Top"]

    import json
    import tomllib

    data = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    assert json.loads(data["categories"]) == ["Top"]
    assert data["section"]["categories"] == ["Nested"]


def test_legacy_cp1252_categories_migrates_to_utf8(tmp_path):
    # The shared reader accepts CP1252 (a locale-codec build wrote it); the
    # migration must decode the same way or a legacy em dash in the header
    # raises UnicodeDecodeError on load and the program never starts.
    import json
    import tomllib

    cfg_path = tmp_path / "config.toml"
    cfg_path.write_bytes(
        b"# ensqsqed local config \x97 gitignored, safe to delete.\n"
        b'categories = ["Bass"]\n'
    )

    loaded = cfg.load_ui_state(str(cfg_path))
    assert loaded["categories"] == ["Bass"]

    # The write-back repairs the encoding: the file is now valid UTF-8 and
    # parses, with categories as a scalar JSON string.
    text = cfg_path.read_text(encoding="utf-8")
    data = tomllib.loads(text)
    assert isinstance(data["categories"], str)
    assert json.loads(data["categories"]) == ["Bass"]

    # The repaired file is no longer wedged: a follow-up save succeeds.
    cfg.save_ui_state(path=str(cfg_path), slot_cursor=1)
    assert cfg.load_ui_state(str(cfg_path))["slot_cursor"] == 1
