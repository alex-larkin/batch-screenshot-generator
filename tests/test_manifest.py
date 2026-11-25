# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
import json
from pathlib import Path

from bsg.apks import ApkInfo
from bsg.manifest import Manifest, file_digest, fingerprint, version_label


def test_fingerprint_stable_and_order_sensitive():
    assert fingerprint("a", 1, {"x": 1, "y": 2}) == fingerprint("a", 1, {"y": 2, "x": 1})
    assert fingerprint("a", "b") != fingerprint("b", "a")


def test_manifest_roundtrip_and_atomic_save(tmp_path):
    path = tmp_path / "cache" / "manifest.json"
    m = Manifest.load(path)
    assert m.get("capture:QUR:phone:home") is None
    m.put("capture:QUR:phone:home", "fp1", raw="a.png")
    m.versions = {"QUR": "1.0 (1)"}
    m.previous_anchors = {"shot:s:QUR:phone:01": {"a": [1, 2]}}
    m.save()
    assert not list(path.parent.glob("*.tmp"))
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == 1
    m2 = Manifest.load(path)
    assert m2.get("capture:QUR:phone:home") == {"fp": "fp1", "raw": "a.png"}
    assert m2.is_fresh("capture:QUR:phone:home", "fp1")
    assert not m2.is_fresh("capture:QUR:phone:home", "other")
    assert not m2.is_fresh("missing", "fp1")
    assert m2.versions == {"QUR": "1.0 (1)"}
    assert m2.previous_anchors == {"shot:s:QUR:phone:01": {"a": [1, 2]}}
    assert m2.load_warning is None


def test_corrupt_manifest_is_set_aside(tmp_path):
    path = tmp_path / "manifest.json"
    path.write_text("{not json", encoding="utf-8")
    m = Manifest.load(path)
    assert m.entries == {} and m.load_warning
    assert not path.exists()
    assert list(tmp_path.glob("manifest.json.corrupt-*"))


def test_file_digest_changes_with_content(tmp_path):
    f = tmp_path / "f.bin"
    f.write_bytes(b"abc")
    d1 = file_digest(f)
    assert d1 == file_digest(f)
    f.write_bytes(b"abcd")
    assert file_digest(f) != d1


def test_version_label():
    info = ApkInfo(Path("x.apk"), "p", 2, "14.7.2", [], 0.0)
    assert version_label(info) == "14.7.2 (2)"


def test_apk_cache_round_trips(tmp_path):
    m = Manifest(tmp_path / "m.json")
    m.apk_cache["x.apk"] = {"size": 1, "mtime_ns": 2, "package": "p", "version_code": 3,
                            "version_name": "1", "schemes": []}
    m.save()
    assert Manifest.load(tmp_path / "m.json").apk_cache == m.apk_cache


# ---------------------------------------------------------------- final fix wave

def test_save_survives_a_transient_dropbox_lock(tmp_path, locked_replace):
    m = Manifest(tmp_path / "m.json")
    m.versions = {"QUR": "1 (1)"}
    calls = locked_replace(3)
    m.save()
    assert len(calls) == 4
    assert Manifest.load(tmp_path / "m.json").versions == {"QUR": "1 (1)"}
    assert not list(tmp_path.glob("*.tmp"))
