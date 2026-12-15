# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""End to end: the real pipeline against the real QXH app on the phone emulator."""

import threading

import pytest
import yaml
from PIL import Image

from bsg import pipeline
from bsg.config import load_project
from bsg.pipeline import Selection
from bsg.settings import Settings
from local_paths import APK_FOLDER, SDK, SKIP_NO_APK, SKIP_NO_SDK, has_adb

pytestmark = pytest.mark.emulator

PROJECT = {
    "project": {"name": "E2E", "apk_folder": str(APK_FOLDER or "")},
    "apps": [{"code": "QXH", "order": 1, "name": "QXH", "package": "org.jawca.panatawabiblia.qxh",
              "apk": "org.jawca.panatawabiblia.qxh-*.apk", "scheme": "panatawabiblia-qxh"}],
    "devices": {"phone": {"avd": "BSG_Phone_API36", "orientation": "portrait"}},
    "assets": {"hand": {"file": "assets/hand.png", "anchor": [30, 2]}},
    "screens": {
        "chapter": {"steps": [{"deep_link": "{scheme}://GEN.12"},
                              {"wait_for": {"id": "menu_font"}}]},
        "font": {"steps": [{"deep_link": "{scheme}://GEN.12"},
                           {"wait_for": {"id": "menu_font"}},
                           {"tap": {"id": "menu_font"}},
                           {"wait_for": {"id": "insideView"}}]},
    },
    "image_sets": {"demo": {
        "devices": ["phone"],
        "naming": "{order}.{code}-{nn}-{slug}",
        "export": {"format": "png"},
        "shots": [
            {"slug": "chapter", "screen": "chapter",
             "overlays": [{"asset": "hand", "at": [540, 1200]}]},
            {"slug": "font", "screen": "font",
             "overlays": [{"ring": {}, "on": {"id": "insideView", "child": [3]}}]},
        ],
    }},
}


@pytest.fixture
def env(tmp_path):
    if not has_adb():
        pytest.skip(SKIP_NO_SDK)
    if not (APK_FOLDER and any(APK_FOLDER.glob("org.jawca.panatawabiblia.qxh-*.apk"))):
        pytest.skip(SKIP_NO_APK)
    proj = tmp_path / "proj"
    (proj / "assets").mkdir(parents=True)
    hand = Image.new("RGBA", (60, 90), (0, 0, 0, 0))
    for x in range(20, 40):
        for y in range(2, 90):
            hand.putpixel((x, y), (240, 200, 160, 255))
    hand.save(proj / "assets" / "hand.png")
    (proj / "project.yaml").write_text(yaml.safe_dump(PROJECT, sort_keys=False), encoding="utf-8")
    return proj, Settings(sdk_root=SDK, projects_dir=tmp_path)


def _run(proj, settings):
    events = []
    summary = pipeline.run(load_project(proj), settings, Selection(), events.append,
                           threading.Event())
    return summary, events


def test_two_shot_run_then_all_fresh(env):
    proj, settings = env
    summary, events = _run(proj, settings)
    assert summary.failed == [] and summary.done == 4
    start = next(e for e in events if e["event"] == "run_start")
    assert (start["captures"], start["shots"]) == (2, 2)
    out = proj / "output" / "demo" / "phone"
    shots = sorted(out.glob("*.png"))
    names = [p.name for p in shots]
    assert any("chapter" in n and "raw" not in n for n in names)
    assert any("font" in n and "raw" not in n for n in names)
    for p in shots:
        assert Image.open(p).size == (1080, 2400)

    summary2, events2 = _run(proj, settings)
    start2 = next(e for e in events2 if e["event"] == "run_start")
    assert (start2["captures"], start2["shots"]) == (0, 0)
    assert summary2.failed == []
