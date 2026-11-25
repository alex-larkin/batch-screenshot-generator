# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
import shutil

import pytest

from bsg.manifest import Manifest
from bsg.release import rotate_if_new_release


def _touch(p):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x")


def _manifest(tmp_path):
    return Manifest.load(tmp_path / "cache" / "manifest.json")


def test_first_run_moves_nothing(tmp_path):
    _touch(tmp_path / "output" / "x.png")
    m = _manifest(tmp_path)
    assert rotate_if_new_release(tmp_path, m, {"QUR": "1 (1)"}) is False
    assert (tmp_path / "output" / "x.png").exists()
    assert m.versions == {"QUR": "1 (1)"}
    assert Manifest.load(m.path).versions == {"QUR": "1 (1)"}


def test_new_release_moves_output_and_clears_previous(tmp_path):
    _touch(tmp_path / "previous_version_images" / "old.png")
    _touch(tmp_path / "previous_version_images" / "_raw" / "oldraw.png")
    _touch(tmp_path / "output" / "onboarding" / "phone" / "a.png")
    _touch(tmp_path / "cache" / "raw" / "r.png")
    m = _manifest(tmp_path)
    m.versions = {"QUR": "14.7.1 (1)"}
    m.put("shot:s:QUR:phone:01", "f", anchors={"k": [1, 2]})
    m.put("shot:s:QUR:phone:02", "f")
    m.put("capture:QUR:phone:home", "f", anchors={"no": 1})
    assert rotate_if_new_release(tmp_path, m, {"QUR": "14.7.2 (2)"}) is True
    prev = tmp_path / "previous_version_images"
    assert not (prev / "old.png").exists()
    assert not (prev / "_raw" / "oldraw.png").exists()
    assert (prev / "onboarding" / "phone" / "a.png").exists()
    assert (prev / "_raw" / "r.png").exists()
    assert (tmp_path / "output").is_dir() and not list((tmp_path / "output").iterdir())
    assert not list((tmp_path / "cache" / "raw").iterdir())
    assert m.entries == {}
    assert m.previous_anchors == {"shot:s:QUR:phone:01": {"k": [1, 2]}}
    assert Manifest.load(m.path).versions == {"QUR": "14.7.2 (2)"}


def test_same_release_moves_nothing(tmp_path):
    _touch(tmp_path / "output" / "x.png")
    m = _manifest(tmp_path)
    m.versions = {"QUR": "1 (1)"}
    m.put("shot:s:QUR:phone:01", "f", anchors={"k": 1})
    assert rotate_if_new_release(tmp_path, m, {"QUR": "1 (1)"}) is False
    assert (tmp_path / "output" / "x.png").exists()
    assert m.get("shot:s:QUR:phone:01") is not None


def test_missing_folders_are_fine(tmp_path):
    m = _manifest(tmp_path)
    m.versions = {"QUR": "1 (1)"}
    assert rotate_if_new_release(tmp_path, m, {"QUR": "2 (2)"}) is False  # nothing to move


def test_failed_move_then_rerun_keeps_rotated_images(tmp_path, monkeypatch):
    _touch(tmp_path / "previous_version_images" / "old.png")
    _touch(tmp_path / "output" / "a.png")
    _touch(tmp_path / "output" / "b.png")
    m = _manifest(tmp_path)
    m.versions = {"QUR": "1 (1)"}
    real_move = shutil.move
    calls = []

    def flaky(src, dst):
        calls.append(src)
        if len(calls) == 2:
            raise OSError("locked")
        return real_move(src, dst)

    monkeypatch.setattr(shutil, "move", flaky)
    with pytest.raises(OSError):
        rotate_if_new_release(tmp_path, m, {"QUR": "2 (2)"})
    prev = tmp_path / "previous_version_images"
    assert len(list(prev.iterdir())) == 1
    saved = Manifest.load(m.path)
    assert saved.rotation_pending is True
    assert saved.versions == {"QUR": "2 (2)"}

    monkeypatch.setattr(shutil, "move", real_move)
    assert rotate_if_new_release(tmp_path, saved, {"QUR": "2 (2)"}) is False
    assert {p.name for p in prev.iterdir()} == {"a.png", "b.png"}
    assert not list((tmp_path / "output").iterdir())
    assert Manifest.load(m.path).rotation_pending is False


def test_empty_output_does_not_wipe_previous_release(tmp_path):
    _touch(tmp_path / "previous_version_images" / "a.png")
    (tmp_path / "output").mkdir()
    m = _manifest(tmp_path)
    m.versions = {"QUR": "1 (1)"}
    assert rotate_if_new_release(tmp_path, m, {"QUR": "2 (2)"}) is False
    assert (tmp_path / "previous_version_images" / "a.png").exists()
    assert Manifest.load(m.path).versions == {"QUR": "2 (2)"}


def test_malformed_entry_does_not_break_rotation(tmp_path):
    _touch(tmp_path / "output" / "a.png")
    m = _manifest(tmp_path)
    m.versions = {"QUR": "1 (1)"}
    m.entries["shot:s:QUR:phone:01"] = 5
    m.entries["shot:s:QUR:phone:02"] = None
    m.entries["shot:s:QUR:phone:03"] = {"fp": "f", "anchors": "bad"}
    m.entries["shot:s:QUR:phone:04"] = {"fp": "f", "anchors": {"k": 1}}
    assert rotate_if_new_release(tmp_path, m, {"QUR": "2 (2)"}) is True
    assert m.previous_anchors == {"shot:s:QUR:phone:04": {"k": 1}}


# ---------------------------------------------------------------- final fix wave

def _released(tmp_path):
    _touch(tmp_path / "output" / "onboarding" / "phone" / "a.png")
    m = _manifest(tmp_path)
    m.versions = {"QUR": "1 (1)", "QXH": "1 (1)"}
    m.put("shot:s:QUR:phone:01", "f", anchors={"k": [1, 2]})
    m.put("shot:s:QXH:phone:01", "g")
    m.save()
    return m


def test_adding_an_app_does_not_rotate(tmp_path):
    m = _released(tmp_path)
    current = {"QUR": "1 (1)", "QXH": "1 (1)", "QAB": "3 (3)"}
    assert rotate_if_new_release(tmp_path, m, current) is False
    assert (tmp_path / "output" / "onboarding" / "phone" / "a.png").exists()
    assert not (tmp_path / "previous_version_images").exists()
    assert set(m.entries) == {"shot:s:QUR:phone:01", "shot:s:QXH:phone:01"}
    assert Manifest.load(m.path).versions == current


def test_removing_an_app_does_not_rotate(tmp_path):
    m = _released(tmp_path)
    assert rotate_if_new_release(tmp_path, m, {"QUR": "1 (1)"}) is False
    assert (tmp_path / "output" / "onboarding" / "phone" / "a.png").exists()
    assert set(m.entries) == {"shot:s:QUR:phone:01", "shot:s:QXH:phone:01"}
    assert Manifest.load(m.path).versions == {"QUR": "1 (1)"}


def test_changing_one_shared_app_rotates_even_while_another_is_added(tmp_path):
    m = _released(tmp_path)
    current = {"QUR": "2 (2)", "QXH": "1 (1)", "QAB": "3 (3)"}
    assert rotate_if_new_release(tmp_path, m, current) is True
    assert (tmp_path / "previous_version_images" / "onboarding" / "phone" / "a.png").exists()
    assert m.entries == {} and Manifest.load(m.path).versions == current


def _failing_save(monkeypatch):
    def save(self):
        raise PermissionError(13, "locked by Dropbox", str(self.path))
    monkeypatch.setattr(Manifest, "save", save)


def test_first_run_save_failure_warns_and_continues(tmp_path, monkeypatch):
    m = _manifest(tmp_path)
    _failing_save(monkeypatch)
    warnings = []
    assert rotate_if_new_release(tmp_path, m, {"QUR": "1 (1)"}, warn=warnings.append) is False
    assert m.versions == {"QUR": "1 (1)"}
    assert len(warnings) == 1 and "locked by Dropbox" in warnings[0]


def test_app_added_save_failure_warns_and_continues(tmp_path, monkeypatch):
    m = _manifest(tmp_path)
    m.versions = {"QUR": "1 (1)"}
    _failing_save(monkeypatch)
    warnings = []
    assert rotate_if_new_release(tmp_path, m, {"QUR": "1 (1)", "QXH": "1 (1)"},
                                 warn=warnings.append) is False
    assert m.versions == {"QUR": "1 (1)", "QXH": "1 (1)"} and len(warnings) == 1


def test_rotation_save_failure_still_stops_the_run(tmp_path, monkeypatch):
    _touch(tmp_path / "output" / "x.png")
    m = _manifest(tmp_path)
    m.versions = {"QUR": "1 (1)"}
    _failing_save(monkeypatch)
    with pytest.raises(PermissionError):
        rotate_if_new_release(tmp_path, m, {"QUR": "2 (2)"}, warn=lambda msg: None)
    assert (tmp_path / "output" / "x.png").exists()
