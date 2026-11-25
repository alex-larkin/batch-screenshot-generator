# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Run a screen's navigation steps against a device through a small Driver interface."""

import logging
import time
from typing import Protocol

from bsg import strings_t
from bsg.config import AppSpec, ConfigError, expand
from bsg.device import Adb
from bsg.uitree import (POINT_NAMES, Node, SelectorError, find, is_visible, parse_hierarchy,
                        parse_point, point_on, validate_selector)

_log = logging.getLogger(__name__)

_SWIPE_SECONDS = 0.3
_DIRECTIONS = ("left", "right", "up", "down")
# direction -> (start, end) as fractions of the screen, along the swipe's axis
_ALONG = {"left": (0.75, 0.25), "right": (0.25, 0.75), "up": (0.75, 0.25), "down": (0.25, 0.75)}
_NO_VALUE = ("launch", "back")
_KINDS = ("deep_link", "launch", "tap", "long_press", "swipe", "scroll_to", "scroll_to_top",
          "drag", "back", "wait_for", "wait", "dismiss_if_present")
_DRAG_SECONDS = 0.6
_ALIGN_MOVE_S = 0.25  # finger moves at once, so it never rests long enough to long-press
_ALIGN_HOLD_S = 0.3  # then rests at the end so the release velocity is ~0 (no fling)
_MIN_MOVE = 24  # reference px; a slower-than-fling drag this short can turn into a long-press
_SAME_PX = 2  # element tops this close count as "did not move"
_ALIGN_INSET = 0.08  # fraction of the container's height kept clear at both ends of a drag
_DEFAULT_CONTAINER = {"id": "viewerPage"}


class StepError(Exception):
    """A step failed. `index` is 0-based; `step` is the step as written. Message is translated."""

    def __init__(self, message: str, index: int, step):
        super().__init__(message)
        self.index = index
        self.step = step


class Driver(Protocol):
    def dump(self) -> str: ...
    def click(self, x: float, y: float) -> None: ...
    def long_click(self, x: float, y: float) -> None: ...
    def swipe(self, x1: float, y1: float, x2: float, y2: float, duration: float) -> None: ...
    def drag_hold(self, x1: float, y1: float, x2: float, y2: float,
                  move_s: float, hold_s: float) -> None: ...
    def press(self, key: str) -> None: ...
    def shell(self, *args: str) -> str: ...
    def screen(self) -> tuple[int, int]: ...


class U2Driver:
    """The real driver: uiautomator2 for UI actions, adb for shell. Connects lazily."""

    def __init__(self, adb: Adb, serial: str):
        self._adb = adb
        self._serial = serial
        self._d = None

    @property
    def _device(self):
        if self._d is None:
            import uiautomator2
            self._d = uiautomator2.connect(self._serial)
        return self._d

    def dump(self) -> str:
        return self._device.dump_hierarchy()

    def click(self, x, y) -> None:
        self._device.click(x, y)

    def long_click(self, x, y) -> None:
        self._device.long_click(x, y, 1.0)

    def swipe(self, x1, y1, x2, y2, duration) -> None:
        self._device.swipe(x1, y1, x2, y2, duration)

    def drag_hold(self, x1, y1, x2, y2, move_s, hold_s) -> None:
        """Touch down and move at once in small steps over `move_s`, rest `hold_s` at the end
        (release velocity ~0, so no fling), then lift. Unlike a slow swipe it never rests
        long enough at the start to count as a long-press (text selection)."""
        touch = self._device.touch
        steps = 10
        touch.down(x1, y1)
        try:
            for i in range(1, steps + 1):
                touch.move(x1 + (x2 - x1) * i / steps, y1 + (y2 - y1) * i / steps)
                time.sleep(move_s / steps)
            time.sleep(hold_s)
        finally:
            touch.up(x2, y2)

    def press(self, key: str) -> None:
        self._device.press(key)

    def shell(self, *args: str) -> str:
        return self._adb.shell(*args)

    def screen(self) -> tuple[int, int]:
        w, h = self._device.window_size()
        return (w, h)


def _split(step, index: int) -> tuple[str, object]:
    """Normalise a step to (kind, value). Plain strings and null/{} values are allowed."""
    if isinstance(step, str):
        return step, None
    if isinstance(step, dict) and len(step) == 1:
        (kind, value), = step.items()
        if isinstance(kind, str):
            return kind, value
    raise StepError(strings_t("error_step_malformed", index=index + 1, kind=str(step)), index, step)


def run_steps(driver: Driver, steps: list, app: AppSpec, density: int, ref_density: int,
              poll_s: float = 0.5, element_timeout_s: float = 15.0, *,
              sleep=time.sleep, clock=time.monotonic) -> None:
    """Run steps in order; raise StepError (with the step's index) on the first failure."""
    k = density / ref_density
    _log.info("Starting %d steps for app %s", len(steps), app.code)
    for index, step in enumerate(steps):
        kind, value = _split(step, index)

        label = [kind]  # a drag names the end ("drag from"/"drag to") while it resolves that end

        def fail(string_id: str, **fmt):
            return StepError(strings_t(string_id, index=index + 1, kind=label[0], **fmt), index, step)

        def selector_of(default_timeout: float, *own_keys: str, source=None) -> tuple[dict, dict]:
            source = value if source is None else source
            if not isinstance(source, dict):
                raise fail("error_step_bad_value", detail="expected a selector")
            sel = dict(source)
            own = {key: sel.pop(key) for key in own_keys if key in sel}
            if "point" in own:
                try:
                    own["point"] = parse_point(own["point"])
                except ValueError:
                    raise fail("error_step_bad_value", detail="point: expected one of "
                               + ", ".join(POINT_NAMES) + ", or {fraction: [fx, fy]} (0 to 1)") from None
            if "offset" in own:
                off = own["offset"]
                if not (isinstance(off, (list, tuple)) and len(off) == 2 and all(
                        isinstance(c, (int, float)) and not isinstance(c, bool) for c in off)):
                    raise fail("error_step_bad_value", detail="offset: expected [x, y]")
            if "timeout" in own_keys:
                own.setdefault("timeout", default_timeout)
                if isinstance(own["timeout"], bool) or not isinstance(
                        own["timeout"], (int, float)) or own["timeout"] < 0:
                    raise fail("error_step_bad_value",
                               detail="timeout: expected a number of seconds, 0 or more")
            try:
                validate_selector(sel)
            except SelectorError as exc:
                raise fail("error_step_selector", detail=str(exc)) from exc
            return sel, own

        def look(sel: dict, screen: tuple[int, int]) -> tuple[Node | None, bool]:
            """(node if visible, dump_was_unreadable). A bad dump counts as 'not found yet'."""
            try:
                root = parse_hierarchy(driver.dump())
            except ValueError:
                return None, True
            node = find(root, sel)
            return (node if node is not None and is_visible(node, screen) else None), False

        def wait_visible(sel: dict, timeout: float) -> tuple[Node | None, tuple[int, int]]:
            deadline = clock() + timeout
            screen = driver.screen()
            while True:
                node, unreadable = look(sel, screen)
                if node is not None:
                    return node, screen
                if clock() >= deadline:
                    if unreadable:
                        raise fail("error_step_unreadable_dump")
                    return None, screen
                sleep(poll_s)

        def aim(node: Node, screen: tuple[int, int], own: dict) -> tuple[int, int]:
            """Screen pixel to act on. Default: centre of the clamped visible bounds. With a
            `point`, the point is taken on the node's full bounds and must be on screen."""
            if "point" in own:
                x, y = point_on(node.bounds, own["point"])
            else:
                left, top, right, bottom = node.bounds
                x, y = point_on((max(left, 0), max(top, 0), min(right, screen[0]),
                                 min(bottom, screen[1])), "center")
            dx, dy = own.get("offset", (0, 0))
            x, y = x + dx * k, y + dy * k
            if not (0 <= x < screen[0] and 0 <= y < screen[1]):
                raise fail("error_step_point_offscreen", x=round(x), y=round(y))
            return round(x), round(y)

        def tap(node: Node, screen: tuple[int, int], long: bool, own: dict | None = None) -> None:
            x, y = aim(node, screen, own or {})
            (driver.long_click if long else driver.click)(x, y)

        def drag() -> None:
            if not isinstance(value, dict):
                raise fail("error_step_bad_value", detail="expected from and to, each a selector")
            for end in ("from", "to"):
                if not isinstance(value.get(end), dict):
                    label[0] = f"{kind} {end}"
                    raise fail("error_step_bad_value", detail="expected a selector")
            unknown = sorted(str(key) for key in value if key not in ("from", "to", "duration"))
            if unknown:
                raise fail("error_step_bad_value", detail="unknown key: " + ", ".join(unknown))
            duration = value.get("duration", _DRAG_SECONDS)
            if isinstance(duration, bool) or not isinstance(duration, (int, float)) or duration < 0:
                raise fail("error_step_bad_value", detail="duration: expected a number of seconds, 0 or more")
            ends = []
            for end in ("from", "to"):
                label[0] = f"{kind} {end}"
                sel, own = selector_of(element_timeout_s, "point", "offset", source=value[end])
                node, screen = wait_visible(sel, element_timeout_s)
                if node is None:
                    raise fail("error_step_timeout", selector=str(sel), seconds=element_timeout_s)
                ends.append(aim(node, screen, own))
            label[0] = kind
            driver.swipe(*ends[0], *ends[1], duration)

        _log.info("Starting step %d (%s)", index + 1, kind)
        if kind not in _KINDS:
            raise fail("error_step_unknown_kind", known=", ".join(_KINDS))

        if kind == "deep_link":
            if not isinstance(value, str) or not value:
                raise fail("error_step_bad_value", detail="expected a link template")
            if app.scheme is None:
                raise fail("error_step_no_scheme", app=app.code)
            try:
                url = expand(value, {"scheme": app.scheme, "code": app.code, "order": app.order})
            except ConfigError as exc:
                raise fail("error_step_bad_value", detail=str(exc)) from exc
            driver.shell("am", "start", "-W", "-a", "android.intent.action.VIEW",
                         "-d", url, app.package)
        elif kind == "launch":
            driver.shell("monkey", "-p", app.package, "-c", "android.intent.category.LAUNCHER", "1")
        elif kind == "back":
            driver.press("back")
        elif kind == "wait":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise fail("error_step_bad_value", detail="expected a number of seconds")
            sleep(value)
        elif kind in ("tap", "long_press"):
            sel, own = selector_of(element_timeout_s, "point", "offset")
            node, screen = wait_visible(sel, element_timeout_s)
            if node is None:
                raise fail("error_step_timeout", selector=str(sel), seconds=element_timeout_s)
            tap(node, screen, kind == "long_press", own)
        elif kind == "wait_for":
            sel, own = selector_of(10, "timeout")
            if wait_visible(sel, own["timeout"])[0] is None:
                raise fail("error_step_timeout", selector=str(sel), seconds=own["timeout"])
        elif kind == "dismiss_if_present":
            sel, own = selector_of(2, "timeout")
            node, screen = wait_visible(sel, own["timeout"])
            if node is not None:
                tap(node, screen, False)
        elif kind == "drag":
            drag()
        elif kind == "swipe":
            _swipe_step(driver, value, k, fail)
        elif kind == "scroll_to_top":
            sel, own = selector_of(element_timeout_s, "container", "margin", "tolerance",
                                   "max_moves")
            for name, default in (("margin", 16), ("tolerance", 12)):
                own.setdefault(name, default)
                if isinstance(own[name], bool) or not isinstance(own[name], (int, float)) \
                        or own[name] < 0:
                    raise fail("error_step_bad_value",
                               detail=f"{name}: expected a number of pixels, 0 or more")
            max_moves = own.setdefault("max_moves", 6)
            if isinstance(max_moves, bool) or not isinstance(max_moves, int) or max_moves < 0:
                raise fail("error_step_bad_value", detail="max_moves: expected a whole number")
            if not isinstance(own.get("container", {}), dict):
                raise fail("error_step_bad_value", detail="container: expected a selector")
            csel, _ = selector_of(element_timeout_s,
                                  source=own.get("container", _DEFAULT_CONTAINER))
            _scroll_to_top(sel, csel, own, wait_visible, element_timeout_s, k, driver, sleep, poll_s,
                           fail)
        elif kind == "scroll_to":
            sel, own = selector_of(0, "direction", "max_swipes")
            direction = own.get("direction", "up")
            max_swipes = own.get("max_swipes", 10)
            if direction not in _DIRECTIONS:
                raise fail("error_step_bad_value", detail=f"direction: {direction}")
            if isinstance(max_swipes, bool) or not isinstance(max_swipes, int) or max_swipes < 0:
                raise fail("error_step_bad_value", detail="max_swipes: expected a whole number")
            screen = driver.screen()
            for swipes in range(max_swipes + 1):
                node, unreadable = look(sel, screen)
                if node is not None:
                    cx, cy = point_on(node.bounds, "center")
                    if 0 <= cx < screen[0] and 0 <= cy < screen[1]:
                        break
                if swipes == max_swipes:
                    if node is None and unreadable:
                        raise fail("error_step_unreadable_dump")
                    raise fail("error_step_scroll_failed", selector=str(sel), swipes=max_swipes)
                driver.drag_hold(*_direction_points(direction, screen), _ALIGN_MOVE_S, _ALIGN_HOLD_S)
                sleep(poll_s)
        _log.info("Completed step %d (%s)", index + 1, kind)
    _log.info("Completed %d steps for app %s", len(steps), app.code)


def _scroll_to_top(sel, csel, own, wait_visible, timeout, k, driver, sleep, poll_s, fail) -> None:
    """Drag the page slowly until the element's top is `margin` below the container's top.
    Stops quietly when the page cannot scroll further (the element stops moving)."""
    margin, tolerance, max_moves = own["margin"] * k, own["tolerance"] * k, own["max_moves"]
    previous = None
    for move in range(max_moves + 1):
        node, screen = wait_visible(sel, timeout)
        if node is None:
            raise fail("error_step_timeout", selector=str(sel), seconds=timeout)
        box, _ = wait_visible(csel, timeout)
        if box is None:
            raise fail("error_step_timeout", selector=str(csel), seconds=timeout)
        left, top, right, bottom = box.bounds
        top, bottom = max(top, 0), min(bottom, screen[1])
        delta = node.bounds[1] - (top + margin)
        if abs(delta) <= tolerance:
            return
        if abs(delta) <= _MIN_MOVE * k:
            _log.info("scroll_to_top: %d px off, within touch slop; left as is", round(abs(delta)))
            return
        if previous is not None and abs(node.bounds[1] - previous) <= _SAME_PX:
            _log.info("verse reached the end of the page (element top stayed at %d)", previous)
            return
        if move == max_moves:
            raise fail("error_step_not_aligned", selector=str(sel), moves=max_moves)
        previous = node.bounds[1]
        usable = (bottom - top) * (1 - 2 * _ALIGN_INSET)
        dist = min(abs(delta), usable)
        sign = 1 if delta > 0 else -1  # content must move up when the element is too low
        y0 = (top + bottom) / 2 + sign * dist / 2
        x = round((max(left, 0) + min(right, screen[0])) / 2)
        driver.drag_hold(x, round(y0), x, round(y0 - sign * dist), _ALIGN_MOVE_S, _ALIGN_HOLD_S)
        sleep(poll_s)


def _direction_points(direction: str, screen: tuple[int, int]) -> tuple[int, int, int, int]:
    w, h = screen
    start, end = _ALONG[direction]
    cx, cy = round(w / 2), round(h / 2)
    if direction in ("left", "right"):
        return (round(w * start), cy, round(w * end), cy)
    return (cx, round(h * start), cx, round(h * end))


def _swipe_step(driver: Driver, value, k: float, fail) -> None:
    if not isinstance(value, dict):
        raise fail("error_step_bad_value", detail="expected direction, or from and to")
    hold = value.get("hold", False)
    if not isinstance(hold, bool):
        raise fail("error_step_bad_value", detail="hold: expected true or false")

    def move(x1, y1, x2, y2) -> None:
        # hold: no-fling drag (as scroll_to uses); otherwise a plain timed swipe
        if hold:
            driver.drag_hold(x1, y1, x2, y2, _ALIGN_MOVE_S, _ALIGN_HOLD_S)
        else:
            driver.swipe(x1, y1, x2, y2, _SWIPE_SECONDS)

    if "direction" in value:
        direction = value["direction"]
        if direction not in _DIRECTIONS:
            raise fail("error_step_bad_value", detail=f"direction: {direction}")
        move(*_direction_points(direction, driver.screen()))
        return
    ends = [value.get("from"), value.get("to")]
    if not all(isinstance(p, (list, tuple)) and len(p) == 2
               and all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in p)
               for p in ends):
        raise fail("error_step_bad_value", detail="expected direction, or from and to as [x, y]")
    (x1, y1), (x2, y2) = ends
    move(x1 * k, y1 * k, x2 * k, y2 * k)
