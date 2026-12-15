# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""The review read-model: one cell per (shot, app) for an image set and device."""

import json

import pytest

from bsg.review import load_review

pytestmark = pytest.mark.usefixtures("cached_apk_reads")


def grid(env):
    return load_review(env.project(), env.settings, "onboarding", "phone")


def test_grid_rows_are_shots_columns_are_apps(env):
    env.run()
    g = grid(env)
    assert g.image_set == "onboarding" and g.device == "phone"
    assert g.shots == [(1, "uno"), (2, "dos")]
    assert g.apps == [(1, "QUR"), (2, "QXH")]
    assert set(g.cells) == {(nn, code) for nn in (1, 2) for code in ("QUR", "QXH")}
    cell = g.cells[(2, "QXH")]
    assert cell.status == "ok" and cell.error is None and cell.warnings == []
    assert cell.path == env.dir / "output" / "onboarding" / "phone" / "2.QXH-02-dos.png"
    assert cell.mtime == cell.path.stat().st_mtime
    assert (cell.image_set, cell.app, cell.device, cell.nn, cell.slug) == (
        "onboarding", "QXH", "phone", 2, "dos")


def test_failed_and_warned_cells_survive_reload(env):
    env.fail_apps = {"QUR"}
    env.run()                                   # QUR fails; QXH is ok
    env.anchor = (140, 100)
    env.fail_apps = set()
    env.run(Selection_for("QXH", 2))            # recapture QXH 2 with a moved anchor
    env.anchor = (100, 100)
    env.fail_apps = {"QUR"}
    # A new process: nothing but the manifest and files on disk
    g = grid(env)
    failed = g.cells[(1, "QUR")]
    assert failed.status == "failed" and "QUR" in failed.error and failed.path is None
    warned = g.cells[(2, "QXH")]
    assert warned.status == "ok" and len(warned.warnings) == 1
    assert "dos" in warned.warnings[0]
    assert g.cells[(1, "QXH")].warnings == []


def Selection_for(app, nn):
    from bsg.pipeline import Selection
    return Selection(apps={app}, shots={nn}, recapture=True)


def test_missing_output_is_missing(env):
    g = grid(env)  # nothing run yet: no manifest at all
    assert all(c.status == "missing" and c.path is None for c in g.cells.values())
    env.run()
    (env.dir / "output" / "onboarding" / "phone" / "2.QXH-01-uno.png").unlink()
    g = grid(env)
    assert g.cells[(1, "QXH")].status == "missing" and g.cells[(1, "QXH")].path is None
    assert g.cells[(1, "QUR")].status == "ok"


def test_changed_overlay_marks_cell_stale(env):
    env.run()
    assert all(c.status == "ok" for c in grid(env).cells.values())
    env.data["image_sets"]["onboarding"]["shots"][1]["overlays"][0]["offset"] = [30, 0]
    env.write()
    g = grid(env)
    assert g.cells[(2, "QUR")].status == "stale" and g.cells[(2, "QXH")].status == "stale"
    assert g.cells[(1, "QUR")].status == "ok"
    assert g.cells[(2, "QUR")].path is not None  # the old image is still there to show


def test_new_apk_marks_cells_stale_without_aapt2(env):
    env.run()
    manifest_path = env.dir / "cache" / "manifest.json"
    assert json.loads(manifest_path.read_text(encoding="utf-8")).get("apk_cache") is not None
    (env.dir / "apks" / "org.x.qur.apk").write_bytes(b"a new build")
    g = grid(env)  # the cached read no longer matches the file: stale, no aapt2 run
    assert g.cells[(1, "QUR")].status == "stale" and g.cells[(1, "QXH")].status == "ok"


def test_old_manifest_entries_without_status_load_as_ok(env):
    env.run()
    m = env.manifest()
    for entry in m.entries.values():
        for key in ("status", "error", "warnings", "overrides_used"):
            entry.pop(key, None)
    m.save()
    g = grid(env)
    assert all(c.status == "ok" and c.warnings == [] and c.error is None
               and c.overrides_used is False for c in g.cells.values())


def test_overrides_flag(env):
    env.data["image_sets"]["onboarding"]["shots"][0]["per_app"] = {"QXH": {"slug": "uno"}}
    env.write()
    env.run()
    g = grid(env)
    assert g.cells[(1, "QXH")].overrides_used is True
    assert g.cells[(1, "QUR")].overrides_used is False


def test_failed_cell_keeps_last_good_path(env):
    env.run()
    good = grid(env).cells[(1, "QUR")].path
    env.fail_apps = {"QUR"}
    env.run(Selection_for("QUR", 1))
    failed = grid(env).cells[(1, "QUR")]
    assert failed.status == "failed" and failed.path is None and failed.last_good_path == good
    assert grid(env).cells[(1, "QXH")].last_good_path is None


def use_export(env, export):
    env.data["image_sets"]["onboarding"]["export"] = export
    env.write()


def test_scaled_path_is_the_scaled_output_when_one_exists(env):
    use_export(env, {"format": "jpg", "scale": {"percent": 50}})
    env.run()
    cell = grid(env).cells[(1, "QUR")]
    out = env.dir / "output" / "onboarding" / "phone"
    assert cell.path == out / "1.QUR-01-uno.png"  # still the full PNG
    assert cell.scaled_path == out / "scaled" / "1.QUR-01-uno.jpg"


def test_scaled_path_none_without_a_scaled_output(env):
    env.run()  # png, no scale
    assert all(c.scaled_path is None for c in grid(env).cells.values())
    use_export(env, {"format": "jpg"})  # a full-size jpg copy is not a scaled output
    env.run()
    assert all(c.scaled_path is None for c in grid(env).cells.values())


def test_scaled_path_none_when_the_file_is_gone(env):
    use_export(env, {"format": "jpg", "scale": {"percent": 50}})
    env.run()
    good = grid(env).cells[(1, "QUR")]
    env.fail_apps = {"QUR"}
    env.run(Selection_for("QUR", 1))
    failed = grid(env).cells[(1, "QUR")]
    assert failed.status == "failed" and failed.scaled_path == good.scaled_path  # last good one
    good.scaled_path.unlink()
    assert grid(env).cells[(1, "QUR")].scaled_path is None
