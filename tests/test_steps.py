# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
import pytest

from bsg.config import AppSpec
from bsg.steps import StepError, run_steps


def _xml(*nodes):
    body = "".join(
        f'<node text="{t}" resource-id="" class="android.widget.Button" content-desc="" '
        f'clickable="true" bounds="[{b[0]},{b[1]}][{b[2]},{b[3]}]" />' for t, b in nodes)
    return f"<hierarchy>{body}</hierarchy>"


EMPTY = _xml()
OK = _xml(("OK", (100, 200, 300, 400)))


class FakeDriver:
    def __init__(self, dumps=(EMPTY,), screen=(1080, 2400)):
        self._dumps = list(dumps)
        self._screen = screen
        self.actions = []

    def dump(self):
        self.actions.append(("dump",))
        return self._dumps.pop(0) if len(self._dumps) > 1 else self._dumps[0]

    def click(self, x, y):
        self.actions.append(("click", x, y))

    def long_click(self, x, y):
        self.actions.append(("long_click", x, y))

    def swipe(self, x1, y1, x2, y2, duration):
        self.actions.append(("swipe", x1, y1, x2, y2, duration))

    def drag_hold(self, x1, y1, x2, y2, move_s, hold_s):
        self.actions.append(("drag_hold", x1, y1, x2, y2, move_s, hold_s))

    def press(self, key):
        self.actions.append(("press", key))

    def shell(self, *args):
        self.actions.append(("shell", *args))
        return ""

    def screen(self):
        return self._screen


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, s):
        self.now += s


APP = AppSpec(code="qur", order=1, name="Quechua", package="org.jawca.biblia.qur",
              apk="x.apk", scheme="chaupibiblia-qur")


def run(driver, steps, app=APP, density=420, ref=420):
    clock = Clock()
    run_steps(driver, steps, app, density, ref, sleep=clock.sleep, clock=clock)


def clicks(d):
    return [a for a in d.actions if a[0] == "click"]


def holds(d):
    return [a for a in d.actions if a[0] == "drag_hold"]


def swipes(d):
    return [a for a in d.actions if a[0] == "swipe"]


def test_deep_link_expands_scheme():
    d = FakeDriver()
    run(d, [{"deep_link": "{scheme}://GEN.12"}])
    assert d.actions[0][0] == "shell"
    assert d.actions[0][-3:] == ("-d", "chaupibiblia-qur://GEN.12", "org.jawca.biblia.qur")


def test_deep_link_without_scheme_errors():
    app = AppSpec(code="qur", order=1, name="Q", package="p", apk="x")
    with pytest.raises(StepError) as e:
        run(FakeDriver(), [{"deep_link": "{scheme}://GEN.12"}], app=app)
    assert e.value.index == 0 and "scheme" in str(e.value)


def test_launch_all_forms():
    for step in ({"launch": {}}, {"launch": None}, "launch"):
        d = FakeDriver()
        run(d, [step])
        assert d.actions == [("shell", "monkey", "-p", "org.jawca.biblia.qur",
                              "-c", "android.intent.category.LAUNCHER", "1")]


def test_tap_waits_until_visible():
    d = FakeDriver([EMPTY, OK])
    run(d, [{"tap": {"text": "OK"}}])
    assert clicks(d) == [("click", 200, 300)]


def test_long_press():
    d = FakeDriver([OK])
    run(d, [{"long_press": {"text": "OK"}}])
    assert ("long_click", 200, 300) in d.actions


def test_tap_times_out():
    with pytest.raises(StepError) as e:
        run(FakeDriver([EMPTY]), [{"tap": {"text": "OK"}}])
    assert e.value.index == 0


def test_wait_for_times_out_with_step_index():
    with pytest.raises(StepError) as e:
        run(FakeDriver([EMPTY]), ["back", "back", {"wait_for": {"text": "OK", "timeout": 1}}])
    assert e.value.index == 2
    assert e.value.step == {"wait_for": {"text": "OK", "timeout": 1}}


def test_wait_for_succeeds():
    d = FakeDriver([EMPTY, OK])
    run(d, [{"wait_for": {"text": "OK"}}])
    assert not clicks(d)


def test_dismiss_if_present_absent_is_noop():
    d = FakeDriver([EMPTY])
    run(d, [{"dismiss_if_present": {"text": "OK", "timeout": 1}}])
    assert not clicks(d)


def test_dismiss_if_present_taps_when_present():
    d = FakeDriver([EMPTY, OK])
    run(d, [{"dismiss_if_present": {"text": "OK"}}])
    assert clicks(d) == [("click", 200, 300)]


def test_swipe_left_coordinates():
    d = FakeDriver()
    run(d, [{"swipe": {"direction": "left"}}])
    assert d.actions == [("swipe", 810, 1200, 270, 1200, 0.3)]


def test_swipe_up_coordinates():
    d = FakeDriver()
    run(d, [{"swipe": {"direction": "up"}}])
    assert d.actions == [("swipe", 540, 1800, 540, 600, 0.3)]


def test_swipe_from_to_scales_by_density():
    d = FakeDriver()
    run(d, [{"swipe": {"from": [100, 200], "to": [300, 400]}}], density=320, ref=420)
    k = 320 / 420
    assert d.actions == [("swipe", 100 * k, 200 * k, 300 * k, 400 * k, 0.3)]


def test_swipe_bad_direction():
    with pytest.raises(StepError):
        run(FakeDriver(), [{"swipe": {"direction": "sideways"}}])


def test_back_and_wait():
    d = FakeDriver()
    clock = Clock()
    run_steps(d, ["back", {"back": {}}, {"wait": 2}], APP, 420, 420,
              sleep=clock.sleep, clock=clock)
    assert d.actions == [("press", "back"), ("press", "back")]
    assert clock.now == 2


def test_scroll_to_swipes_until_visible():
    d = FakeDriver([EMPTY, EMPTY, OK])
    run(d, [{"scroll_to": {"text": "OK", "direction": "up", "max_swipes": 5}}])
    assert len(holds(d)) == 2 and not swipes(d)


def test_scroll_to_uses_drag_hold():
    d = FakeDriver([EMPTY, OK])
    run(d, [{"scroll_to": {"text": "OK", "direction": "up"}}])
    assert holds(d) == [("drag_hold", 540, 1800, 540, 600, 0.25, 0.3)]
    assert not swipes(d)


def test_swipe_hold_true_uses_drag_hold():
    d = FakeDriver()
    run(d, [{"swipe": {"direction": "up", "hold": True}},
            {"swipe": {"from": [100, 200], "to": [300, 400], "hold": True}}])
    assert d.actions == [("drag_hold", 540, 1800, 540, 600, 0.25, 0.3),
                         ("drag_hold", 100, 200, 300, 400, 0.25, 0.3)]


def test_swipe_hold_false_is_a_plain_swipe_and_hold_must_be_bool():
    d = FakeDriver()
    run(d, [{"swipe": {"direction": "up", "hold": False}}])
    assert d.actions == [("swipe", 540, 1800, 540, 600, 0.3)]
    with pytest.raises(StepError):
        run(FakeDriver(), [{"swipe": {"direction": "up", "hold": "yes"}}])


def test_scroll_to_gives_up():
    d = FakeDriver([EMPTY])
    with pytest.raises(StepError):
        run(d, [{"scroll_to": {"text": "OK", "max_swipes": 3}}])
    assert len(holds(d)) == 3


def test_unknown_kind():
    with pytest.raises(StepError) as e:
        run(FakeDriver(), ["back", {"dance": 1}])
    assert e.value.index == 1


def test_invalid_selector_wrapped():
    with pytest.raises(StepError) as e:
        run(FakeDriver(), [{"tap": {"bogus": "x"}}])
    assert e.value.index == 0 and "bogus" in str(e.value)


def test_tap_clamps_to_screen_bottom():
    d = FakeDriver([_xml(("OK", (0, 2300, 1080, 3000)))])
    run(d, [{"tap": {"text": "OK"}}])
    assert clicks(d) == [("click", 540, 2350)]


def test_tap_clamps_to_screen_left():
    d = FakeDriver([_xml(("OK", (-500, 100, 100, 300)))])
    run(d, [{"tap": {"text": "OK"}}])
    assert clicks(d) == [("click", 50, 200)]


def test_scroll_to_continues_until_centre_on_screen():
    partly = _xml(("OK", (0, 2300, 1080, 3000)))
    d = FakeDriver([partly, OK])
    run(d, [{"scroll_to": {"text": "OK"}}])
    assert len(holds(d)) == 1
    d = FakeDriver([EMPTY, partly, OK])
    run(d, [{"scroll_to": {"text": "OK"}}])
    assert len(holds(d)) == 2


@pytest.mark.parametrize("bad", ["5", None, -1, True])
def test_bad_timeout_is_step_error(bad):
    with pytest.raises(StepError) as e:
        run(FakeDriver([OK]), [{"wait_for": {"text": "OK", "timeout": bad}}])
    assert e.value.index == 0


def test_garbage_dump_retries():
    d = FakeDriver(["", "<not xml", OK])
    run(d, [{"tap": {"text": "OK"}}])
    assert clicks(d) == [("click", 200, 300)]


def test_unreadable_dump_at_deadline():
    with pytest.raises(StepError) as e:
        run(FakeDriver([""]), [{"wait_for": {"text": "OK", "timeout": 1}}])
    assert e.value.index == 0 and "readable" in str(e.value).lower()


def test_swipe_right_and_down():
    d = FakeDriver()
    run(d, [{"swipe": {"direction": "right"}}, {"swipe": {"direction": "down"}}])
    assert d.actions == [("swipe", 270, 1200, 810, 1200, 0.3),
                         ("swipe", 540, 600, 540, 1800, 0.3)]


def test_two_key_step_is_malformed():
    with pytest.raises(StepError) as e:
        run(FakeDriver(), [{"tap": {"text": "OK"}, "back": {}}])
    assert e.value.index == 0


def test_default_element_timeout_is_15_seconds():
    import inspect
    assert inspect.signature(run_steps).parameters["element_timeout_s"].default == 15.0


# ---- positions within an element, and drag
SLIDER = _xml(("slider", (100, 1000, 900, 1100)))


def test_tap_with_fraction_point():
    d = FakeDriver([SLIDER])
    run(d, [{"tap": {"text": "slider", "point": {"fraction": [0.25, 0.5]}}}])
    assert clicks(d) == [("click", 300, 1050)]


def test_tap_with_named_point_and_offset_scaled():
    d = FakeDriver([SLIDER])
    run(d, [{"long_press": {"text": "slider", "point": "left", "offset": [10, -5]}}],
        density=840, ref=420)
    assert [a for a in d.actions if a[0] == "long_click"] == [("long_click", 120, 1040)]


def _offscreen_text(x, y, kind="tap"):
    from bsg import strings_t
    return strings_t("error_step_point_offscreen", index=1, kind=kind, x=x, y=y)


def test_tap_point_outside_screen_fails():
    d = FakeDriver([SLIDER], screen=(500, 2400))
    with pytest.raises(StepError) as e:
        run(d, [{"tap": {"text": "slider", "point": "right"}}])
    assert str(e.value) == _offscreen_text(900, 1050)
    assert not clicks(d)


def test_tap_offset_outside_screen_fails():
    d = FakeDriver([SLIDER])
    with pytest.raises(StepError) as e:
        run(d, [{"tap": {"text": "slider", "offset": [-600, 0]}}])
    assert str(e.value) == _offscreen_text(-100, 1050)
    assert not clicks(d)


def test_screen_edge_pixel_is_off_screen():
    with pytest.raises(StepError) as e:
        run(FakeDriver([SLIDER], screen=(900, 2400)), [{"tap": {"text": "slider", "point": "right"}}])
    assert str(e.value) == _offscreen_text(900, 1050)


@pytest.mark.parametrize("extra", [{"point": "middle"}, {"point": {"fraction": [2, 0]}},
                                   {"offset": [1]}, {"offset": "x"}])
def test_tap_bad_point_or_offset(extra):
    with pytest.raises(StepError):
        run(FakeDriver([SLIDER]), [{"tap": {"text": "slider", **extra}}])


def test_drag_between_points():
    d = FakeDriver([SLIDER])
    run(d, [{"drag": {"from": {"text": "slider", "point": {"fraction": [0.25, 0.5]}},
                      "to": {"text": "slider", "point": {"fraction": [0.75, 0.5]}, "offset": [0, 10]},
                      "duration": 0.8}}])
    assert d.actions[-1] == ("swipe", 300, 1050, 700, 1060, 0.8)


def test_drag_default_duration():
    d = FakeDriver([SLIDER])
    run(d, [{"drag": {"from": {"text": "slider"}, "to": {"text": "slider", "point": "right", "offset": [-1, 0]}}}])
    assert d.actions[-1] == ("swipe", 500, 1050, 899, 1050, 0.6)


def _drag_error(value, screen=(1080, 2400)):
    with pytest.raises(StepError) as e:
        run_steps(FakeDriver([SLIDER], screen=screen), [{"drag": value}], APP, 420, 420,
                  element_timeout_s=0)
    return str(e.value)


def test_drag_to_missing():
    from bsg import strings_t
    assert _drag_error({"from": {"text": "slider"}}) == strings_t(
        "error_step_bad_value", index=1, kind="drag to", detail="expected a selector")


def test_drag_from_not_a_selector():
    from bsg import strings_t
    assert _drag_error({"from": "x", "to": {"text": "slider"}}) == strings_t(
        "error_step_bad_value", index=1, kind="drag from", detail="expected a selector")


def test_drag_value_not_a_mapping():
    from bsg import strings_t
    assert _drag_error("x") == strings_t(
        "error_step_bad_value", index=1, kind="drag", detail="expected from and to, each a selector")


def test_drag_missing_element_names_the_end():
    from bsg import strings_t
    assert _drag_error({"from": {"text": "slider"}, "to": {"text": "nope"}}) == strings_t(
        "error_step_timeout", index=1, kind="drag to", selector="{'text': 'nope'}", seconds=0)


@pytest.mark.parametrize("duration", [-1, True, "fast"])
def test_drag_bad_duration(duration):
    from bsg import strings_t
    ends = {"from": {"text": "slider"}, "to": {"text": "slider"}}
    assert _drag_error({**ends, "duration": duration}) == strings_t(
        "error_step_bad_value", index=1, kind="drag",
        detail="duration: expected a number of seconds, 0 or more")


def test_drag_unknown_key():
    from bsg import strings_t
    ends = {"from": {"text": "slider"}, "to": {"text": "slider"}}
    assert _drag_error({**ends, "duraton": 1}) == strings_t(
        "error_step_bad_value", index=1, kind="drag", detail="unknown key: duraton")


def test_drag_end_off_screen_names_the_end():
    ends = {"from": {"text": "slider"}, "to": {"text": "slider", "point": "right"}}
    assert _drag_error(ends, screen=(500, 2400)) == _offscreen_text(900, 1050, "drag to")
    ends = {"from": {"text": "slider", "point": "right"}, "to": {"text": "slider"}}
    assert _drag_error(ends, screen=(500, 2400)) == _offscreen_text(900, 1050, "drag from")


# scroll_to_top

def _page(verse_top, container=(0, 200, 1080, 2200)):
    nodes = [("", container, "viewerPage")]
    if verse_top is not None:
        nodes.append(("16", (40, verse_top, 100, verse_top + 60), ""))
    body = "".join(
        f'<node text="{t}" resource-id="{rid}" class="android.view.View" content-desc="" '
        f'clickable="false" bounds="[{b[0]},{b[1]}][{b[2]},{b[3]}]" />' for t, b, rid in nodes)
    return f"<hierarchy>{body}</hierarchy>"


TOP = {"text": "16"}


def _pages(*tops):
    """One page per position, each served twice: a loop pass dumps for the element, then the container."""
    return [_page(t) for t in tops for _ in range(2)]


def test_scroll_to_top_already_aligned_does_not_move():
    d = FakeDriver([_page(216)])
    run(d, [{"scroll_to_top": TOP}])
    assert not holds(d)


def test_scroll_to_top_converges_in_one_move():
    d = FakeDriver(_pages(1000, 212))
    run(d, [{"scroll_to_top": TOP}])
    (_, x, y0, x2, y1, move_s, hold_s), = holds(d)
    assert x == x2 == 540 and y0 - y1 == 1000 - 216 and 0.1 <= move_s <= 0.5 and hold_s >= 0.2
    assert 200 <= y1 < y0 <= 2200


def test_scroll_to_top_needs_two_moves():
    d = FakeDriver(_pages(2000, 900, 220))
    run(d, [{"scroll_to_top": TOP}])
    assert len(holds(d)) == 2
    assert all(200 <= s[2] <= 2200 and 200 <= s[4] <= 2200 for s in holds(d))


def test_scroll_to_top_scrolls_the_other_way_when_too_high():
    d = FakeDriver(_pages(100, 216))
    run(d, [{"scroll_to_top": TOP}])
    (_, _, y0, _, y1, _, _), = holds(d)
    assert y1 > y0  # finger moves down, content moves down


def test_scroll_to_top_stops_quietly_at_the_end_of_the_page(caplog):
    d = FakeDriver(_pages(1500, 1400, 1400))
    with caplog.at_level("INFO"):
        run(d, [{"scroll_to_top": TOP}])
    assert len(holds(d)) == 2
    assert "end of the page" in caplog.text


def test_scroll_to_top_still_moving_after_max_moves_fails():
    d = FakeDriver(_pages(2000, 1800, 1600))
    with pytest.raises(StepError) as e:
        run(d, [{"scroll_to_top": {"text": "16", "max_moves": 2}}])
    assert e.value.index == 0 and "2 moves" in str(e.value)


def test_scroll_to_top_element_not_found():
    with pytest.raises(StepError) as e:
        run(FakeDriver([_page(None)]), [{"scroll_to_top": {"text": "16", "container": {"id": "viewerPage"}}}])
    assert e.value.index == 0 and "did not appear" in str(e.value)


def test_scroll_to_top_container_not_found():
    with pytest.raises(StepError) as e:
        run(FakeDriver([_page(500)]), [{"scroll_to_top": {"text": "16", "container": {"id": "nope"}}}])
    assert "nope" in str(e.value)


def test_scroll_to_top_scales_margin_and_tolerance_by_density():
    d = FakeDriver([_page(1000, (0, 400, 2160, 4400)), _page(440, (0, 400, 2160, 4400))])
    run(d, [{"scroll_to_top": TOP}], density=840)  # k = 2: target 432, tolerance 24
    (_, _, y0, _, y1, _, _), = holds(d)
    assert y0 - y1 == 1000 - 432


@pytest.mark.parametrize("value", [
    "text", {"text": "16", "margin": "x"}, {"text": "16", "tolerance": -1},
    {"text": "16", "max_moves": 1.5}, {"text": "16", "max_moves": True},
    {"text": "16", "container": "viewerPage"}, {"text": "16", "container": {"bogus": 1}},
    {"bogus": "16"}])
def test_scroll_to_top_validation_errors(value):
    with pytest.raises(StepError) as e:
        run(FakeDriver([_page(500)]), [{"scroll_to_top": value}])
    assert e.value.index == 0


def test_scroll_to_top_small_delta_is_left_alone_not_dragged(caplog):
    # 20 px off (tolerance 12 -> outside), but a 1 s drag that short could long-press
    d = FakeDriver(_pages(236))
    with caplog.at_level("INFO"):
        run(d, [{"scroll_to_top": TOP}])
    assert not holds(d)
    assert "within touch slop; left as is" in caplog.text


def test_scroll_to_top_touch_slop_scales_with_density():
    d = FakeDriver([_page(1000, (0, 400, 2160, 4400)), _page(440, (0, 400, 2160, 4400))])
    run(d, [{"scroll_to_top": {"text": "16", "tolerance": 0}}], density=840)  # slop 48 px
    assert len(holds(d)) == 1
    d = FakeDriver([_page(432 + 40, (0, 400, 2160, 4400))])
    run(d, [{"scroll_to_top": {"text": "16", "tolerance": 0}}], density=840)  # 40 <= 48
    assert not holds(d)


def test_scroll_to_top_end_of_page_tolerates_one_pixel_jitter(caplog):
    d = FakeDriver(_pages(1500, 1400, 1399))
    with caplog.at_level("INFO"):
        run(d, [{"scroll_to_top": TOP}])
    assert len(holds(d)) == 2
    assert "end of the page" in caplog.text


def test_scroll_to_top_never_uses_a_plain_slow_swipe():
    d = FakeDriver(_pages(1000, 212))
    run(d, [{"scroll_to_top": TOP}])
    assert not swipes(d) and len(holds(d)) == 1
