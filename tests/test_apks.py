# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
import subprocess
from pathlib import Path

import pytest

from bsg import apks
from bsg.apks import (
    ApkError,
    ApkInfo,
    filename_version,
    newest_apk,
    parse_badging,
    parse_schemes,
    pick_newest,
    read_apk,
    scan_folder,
)

FIX = Path(__file__).parent / "fixtures"
AAPT2 = Path(r"C:\sdk3\build-tools\36.1.0\aapt2.exe")
QXH_APK = Path(r"C:\Dropbox\App Builder\Scripture Apps\Apk Output\org.jawca.panatawabiblia.qxh-14.7.2.apk")


def info(code=1, name="14.7.1", path="x-14.7.1.apk", mtime=0.0, package="p"):
    return ApkInfo(Path(path), package, code, name, [], mtime)


def test_parse_badging_qxh():
    pkg, code, name = parse_badging((FIX / "badging_qxh.txt").read_text(encoding="utf-8"))
    assert pkg == "org.jawca.panatawabiblia.qxh"
    assert code == 24
    assert name == "14.7.2"


def test_parse_badging_missing_raises():
    with pytest.raises(ApkError):
        parse_badging("package: name='a' versionCode='1'\n")
    with pytest.raises(ApkError):
        parse_badging("nothing here")


def test_parse_schemes_qxh():
    assert parse_schemes((FIX / "xmltree_qxh.txt").read_text(encoding="utf-8")) == ["panatawabiblia-qxh"]


def test_parse_schemes_dedupes_in_order():
    def line(s):
        return f'A: http://schemas.android.com/apk/res/android:scheme(0x01010027)="{s}" (Raw: "{s}")'
    text = "\n".join(line(s) for s in ["b", "https", "a", "b", "HTTP", "genericidp", "recaptcha"])
    assert parse_schemes(text) == ["b", "a"]


def test_filename_version():
    assert filename_version("qur_Biblia_Chaupi-14.7.1.apk") == (14, 7, 1)
    assert filename_version("alabashun_panatahua.apk") is None


def test_pick_newest_prefers_version_code_then_mtime():
    old_high = info(code=200, mtime=1.0)
    new_low = info(code=199, mtime=9.0)
    assert pick_newest([new_low, old_high]) is old_high
    a = info(code=200, mtime=1.0)
    b = info(code=200, mtime=5.0)
    assert pick_newest([a, b]) is b


def test_pick_newest_version_name_numeric_and_non_numeric_lowest():
    assert pick_newest([info(name="14.10"), info(name="14.9")]).version_name == "14.10"
    assert pick_newest([info(name="beta"), info(name="1")]).version_name == "1"


def test_pick_newest_filename_version_before_mtime():
    a = info(path="x-14.7.2.apk", mtime=1.0)
    b = info(path="x-14.7.1.apk", mtime=9.0)
    assert pick_newest([a, b]) is a


def fake_run_factory(table, calls=None):
    """table: apk filename -> (returncode, badging_text, xml_text) or an Exception."""
    def fake_run(cmd, **kw):
        assert kw.get("timeout") is not None
        assert not kw.get("shell")
        if calls is not None:
            calls.append(cmd)
        entry = table[Path(cmd[-1]).name]
        if isinstance(entry, Exception):
            raise entry
        rc, badging, xml = entry
        out = badging if cmd[2] == "badging" else xml
        return subprocess.CompletedProcess(cmd, rc, out, "boom" if rc else "")
    return fake_run


BADGING = "package: name='{p}' versionCode='{c}' versionName='{n}' x='y'\n"
XML = 'A: http://schemas.android.com/apk/res/android:scheme(0x01010027)="myapp" (Raw: "myapp")\n'


def ok(p="org.x", c=5, n="1.0"):
    return (0, BADGING.format(p=p, c=c, n=n), XML)


def test_read_apk(monkeypatch, tmp_path):
    f = tmp_path / "a.apk"
    f.write_bytes(b"x")
    calls = []
    monkeypatch.setattr(apks.subprocess, "run", fake_run_factory({"a.apk": ok()}, calls))
    got = read_apk(f, Path("aapt2.exe"), 5)
    assert (got.package, got.version_code, got.version_name, got.schemes) == ("org.x", 5, "1.0", ["myapp"])
    assert got.mtime == f.stat().st_mtime
    assert calls[0] == ["aapt2.exe", "dump", "badging", str(f)]
    assert calls[1] == ["aapt2.exe", "dump", "xmltree", "--file", "AndroidManifest.xml", str(f)]


def test_read_apk_nonzero_raises_naming_file(monkeypatch, tmp_path):
    f = tmp_path / "bad.apk"
    f.write_bytes(b"x")
    monkeypatch.setattr(apks.subprocess, "run", fake_run_factory({"bad.apk": (1, "", "")}))
    with pytest.raises(ApkError, match="bad.apk"):
        read_apk(f, Path("aapt2.exe"), 5)


def test_read_apk_timeout_raises_naming_file(monkeypatch, tmp_path):
    f = tmp_path / "slow.apk"
    f.write_bytes(b"x")
    exc = subprocess.TimeoutExpired("aapt2", 5)
    monkeypatch.setattr(apks.subprocess, "run", fake_run_factory({"slow.apk": exc}))
    with pytest.raises(ApkError, match="slow.apk"):
        read_apk(f, Path("aapt2.exe"), 5)


def test_decode_problem_cannot_abort_scan(monkeypatch, tmp_path):
    # Like real subprocess.run: undecodable output raises unless errors="replace" is passed.
    (tmp_path / "a.apk").write_bytes(b"x")
    (tmp_path / "b.apk").write_bytes(b"x")
    table = {"a.apk": ok("org.x", 1, "1"), "b.apk": ok("org.x", 2, "2")}
    inner = fake_run_factory(table)

    def run(cmd, **kw):
        if kw.get("errors") != "replace":
            raise UnicodeDecodeError("utf-8", bytes([255]), 0, 1, "invalid start byte")
        return inner(cmd, **kw)

    monkeypatch.setattr(apks.subprocess, "run", run)
    groups, skipped = scan_folder(tmp_path, Path("aapt2.exe"), 5)
    assert skipped == []
    assert len(groups["org.x"]) == 2


def test_file_vanishing_before_stat_is_skipped(monkeypatch, tmp_path):
    f = tmp_path / "gone.apk"  # never created, as if deleted after the glob
    monkeypatch.setattr(apks.subprocess, "run", fake_run_factory({"gone.apk": ok()}))
    with pytest.raises(ApkError, match="gone.apk"):
        read_apk(f, Path("aapt2.exe"), 5)


def test_scan_folder_skips_file_deleted_after_glob(monkeypatch, tmp_path):
    (tmp_path / "a.apk").write_bytes(b"x")
    ghost = tmp_path / "ghost.apk"
    monkeypatch.setattr(Path, "glob", lambda self, pat: [tmp_path / "a.apk", ghost])
    monkeypatch.setattr(
        apks.subprocess, "run", fake_run_factory({"a.apk": ok(), "ghost.apk": ok()})
    )
    groups, skipped = scan_folder(tmp_path, Path("aapt2.exe"), 5)
    assert len(groups["org.x"]) == 1
    assert [p.name for p, _ in skipped] == ["ghost.apk"]


def make_folder(tmp_path):
    for n in ("a.apk", "b.apk", "c.apk", "notes.txt"):
        (tmp_path / n).write_bytes(b"x")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "d.apk").write_bytes(b"x")
    return {
        "a.apk": ok("org.x", 5, "1.0"),
        "b.apk": ok("org.x", 6, "1.1"),
        "c.apk": (1, "", ""),
        "d.apk": ok("org.y", 1, "1"),
    }


def test_scan_folder_groups_skips_and_does_not_recurse(monkeypatch, tmp_path):
    table = make_folder(tmp_path)
    monkeypatch.setattr(apks.subprocess, "run", fake_run_factory(table))
    groups, skipped = scan_folder(tmp_path, Path("aapt2.exe"), 5)
    assert list(groups) == ["org.x"]
    assert sorted(i.version_code for i in groups["org.x"]) == [5, 6]
    assert [p.name for p, _ in skipped] == ["c.apk"]
    assert "c.apk" in skipped[0][1]


def test_newest_apk(monkeypatch, tmp_path):
    table = make_folder(tmp_path)
    monkeypatch.setattr(apks.subprocess, "run", fake_run_factory(table))
    assert newest_apk(tmp_path, "org.x", Path("aapt2.exe"), 5).version_code == 6
    with pytest.raises(ApkError, match="org.nope"):
        newest_apk(tmp_path, "org.nope", Path("aapt2.exe"), 5)


@pytest.mark.skipif(not (AAPT2.exists() and QXH_APK.exists()), reason="aapt2 or QXH APK missing")
def test_read_apk_real_qxh():
    got = read_apk(QXH_APK, AAPT2, 60)
    assert got.package == "org.jawca.panatawabiblia.qxh"
    assert got.version_name == "14.7.2"
    assert got.schemes == ["panatawabiblia-qxh"]


def test_scan_folder_reuses_cached_reads_until_size_or_mtime_changes(monkeypatch, tmp_path):
    table = make_folder(tmp_path)
    calls = []
    monkeypatch.setattr(apks.subprocess, "run", fake_run_factory(table, calls))
    cache = {}
    groups, skipped = scan_folder(tmp_path, Path("aapt2.exe"), 5, cache)
    first = len(calls)
    assert first == 5  # a and b: badging + xmltree each; c: badging only (it fails)
    assert sorted(Path(k).name for k in cache) == ["a.apk", "b.apk"]  # failures are not cached
    calls.clear()
    groups2, skipped2 = scan_folder(tmp_path, Path("aapt2.exe"), 5, cache)
    assert [Path(c[-1]).name for c in calls] == ["c.apk"]  # only the unreadable file re-read
    assert sorted(i.version_code for i in groups2["org.x"]) == [5, 6]
    assert groups2["org.x"][0].mtime == (tmp_path / "a.apk").stat().st_mtime
    assert groups2["org.x"][0].schemes == ["myapp"]
    assert [p.name for p, _ in skipped2] == ["c.apk"]
    calls.clear()
    (tmp_path / "a.apk").write_bytes(b"xx")  # size changed
    scan_folder(tmp_path, Path("aapt2.exe"), 5, cache)
    assert sorted(Path(c[-1]).name for c in calls if c[2] == "badging") == ["a.apk", "c.apk"]


def test_scan_folder_cache_survives_json_round_trip_and_drops_deleted(monkeypatch, tmp_path):
    import json
    table = make_folder(tmp_path)
    monkeypatch.setattr(apks.subprocess, "run", fake_run_factory(table))
    cache = {}
    scan_folder(tmp_path, Path("aapt2.exe"), 5, cache)
    cache = json.loads(json.dumps(cache))
    (tmp_path / "b.apk").unlink()
    calls = []
    monkeypatch.setattr(apks.subprocess, "run", fake_run_factory(table, calls))
    scan_folder(tmp_path, Path("aapt2.exe"), 5, cache)
    assert [Path(c[-1]).name for c in calls] == ["c.apk"]
    assert sorted(Path(k).name for k in cache) == ["a.apk"]


def test_aapt2_opens_no_console_window(monkeypatch, tmp_path):
    f = tmp_path / "a.apk"
    f.write_bytes(b"x")
    seen = []
    inner = fake_run_factory({"a.apk": ok()})

    def run(cmd, **kw):
        seen.append(kw.get("creationflags", 0))
        return inner(cmd, **kw)

    monkeypatch.setattr(apks.subprocess, "run", run)
    read_apk(f, Path("aapt2.exe"), 5)
    assert seen and all(flags & subprocess.CREATE_NO_WINDOW for flags in seen)
