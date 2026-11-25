# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Pure model of a run's progress, fed the `--json-progress` lines of the engine.

No Qt here. `feed(line)` takes one stdout line; lines that are not JSON objects with an
"event" are counted in `garbage` and ignored. The events (see bsg/cli.py and bsg/pipeline.py):
run_start{captures, shots}, phase{phase, ...}, capture/shot{status, ...}, warning{message} and
exactly one run_end{done, failed, cancelled, exit_code, error?}. A process that exits without
run_end is reported with `process_exited`, which marks the run failed (`crashed`).
"""

import json
from dataclasses import dataclass

from bsg import strings_t

_PHASE_IDS = {
    "resolving_apks": "gui_run_phase_resolving_apks",
    "emulator_starting": "gui_run_phase_emulator_starting",
    "emulator_booting": "gui_run_phase_emulator_booting",
    "emulator_ready": "gui_run_phase_emulator_ready",
    "installing": "gui_run_phase_installing",
    "composing": "gui_run_phase_composing",
}


@dataclass(frozen=True)
class Change:
    """What a fed line changed: kind is "log" (text to append), "progress", "status" or
    "finished"."""
    kind: str
    text: str = ""


def format_elapsed(seconds: float) -> str:
    """0:00, 1:05, or 1:02:05 for an hour or more."""
    s = max(0, int(seconds))
    h, rest = divmod(s, 3600)
    m, sec = divmod(rest, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


class ProgressModel:
    def __init__(self) -> None:
        self.total = 0  # captures + shots planned (from run_start)
        self.done = 0  # jobs that finished OK
        self.failed = 0
        self.warnings = 0
        self.busy = False  # in a phase that has no counts (emulator boot, install, ...)
        self.status_text = strings_t("gui_run_starting")
        self.finished = False
        self.cancelled = False
        self.crashed = False  # the process ended without a run_end
        self.exit_code: int | None = None
        self.error = ""
        self.garbage = 0

    @property
    def completed(self) -> int:
        """Jobs finished one way or the other: what the progress bar counts."""
        return self.done + self.failed

    # ------------------------------------------------------------ input

    def feed(self, line: str) -> list[Change]:
        try:
            event = json.loads(line)
        except ValueError:
            self.garbage += 1
            return []
        if not isinstance(event, dict) or not isinstance(event.get("event"), str):
            self.garbage += 1
            return []
        if self.finished:  # exactly one run_end counts; anything after it is noise
            return []
        try:
            return self._apply(event["event"], event)
        except (TypeError, ValueError, KeyError, OverflowError):  # a known event with unusable fields
            self.garbage += 1
            return []

    def process_exited(self, exit_code: int, start_error: str = "") -> list[Change]:
        """The child process ended. If run_end never arrived, the run failed. `start_error`
        is the system's reason when the process could not even start (shown instead of the
        generic "stopped unexpectedly" text)."""
        if self.finished:
            return []
        self.finished = True
        self.crashed = True
        self.busy = False
        self.exit_code = exit_code
        self.error = start_error or strings_t("gui_run_crashed", code=exit_code)
        self.status_text = self.error
        return [Change("log", self.error), *self._garbage_note(), Change("status"),
                Change("finished")]

    def _garbage_note(self) -> list[Change]:
        if not self.garbage:
            return []
        return [Change("log", strings_t("gui_run_garbage", count=self.garbage))]

    # ------------------------------------------------------------ events

    def _apply(self, kind: str, e: dict) -> list[Change]:
        if kind == "run_start":
            self.total = int(e["captures"]) + int(e["shots"])
            self._counts_status()
            return [Change("progress"), Change("status")]
        if kind in ("capture", "shot"):
            return self._job(kind, e)
        if kind == "phase":
            return self._phase(e)
        if kind == "warning":
            self.warnings += 1
            return [Change("log", strings_t("gui_run_log_warning", message=str(e["message"])))]
        if kind == "run_end":
            return self._end(e)
        return []  # a newer engine's event we do not know: ignore

    def _job(self, kind: str, e: dict) -> list[Change]:
        ok = e.get("status") == "ok"
        error = str(e.get("error", ""))
        if kind == "capture":
            line = strings_t("gui_run_log_capture_ok" if ok else "gui_run_log_capture_failed",
                             app=e.get("app", ""), device=e.get("device", ""),
                             screen=e.get("screen", ""), error=error)
        else:
            line = strings_t("gui_run_log_shot_ok" if ok else "gui_run_log_shot_failed",
                             app=e.get("app", ""), device=e.get("device", ""),
                             nn=f"{int(e.get('nn', 0)):02d}", error=error)
        if ok:
            self.done += 1
        else:
            self.failed += 1
        self.busy = False
        self._counts_status()
        return [Change("log", line), Change("progress"), Change("status")]

    def _phase(self, e: dict) -> list[Change]:
        phase = str(e.get("phase", ""))
        string_id = _PHASE_IDS.get(phase)
        if string_id is None:
            text = strings_t("gui_run_phase_other", phase=phase)
        else:
            text = strings_t(string_id, app=e.get("app", ""), device=e.get("device", ""),
                             elapsed_s=int(e.get("elapsed_s", 0)))
        self.busy = True
        self.status_text = text
        changes = [Change("progress"), Change("status")]
        if phase != "emulator_booting":  # booting repeats every few seconds: keep it off the log
            changes.insert(0, Change("log", text))
        return changes

    def _end(self, e: dict) -> list[Change]:
        done, failed = int(e["done"]), int(e["failed"])
        exit_code = int(e["exit_code"])
        self.done, self.failed = done, failed
        self.cancelled = bool(e.get("cancelled"))
        self.exit_code = exit_code
        self.error = str(e.get("error") or "")
        self.finished = True
        self.busy = False
        if self.error:
            self.status_text = strings_t("gui_run_failed", error=self.error)
        elif self.cancelled:
            self.status_text = strings_t("gui_run_cancelled")
        else:
            self.status_text = strings_t("gui_run_finished")
        return [Change("log", self.status_text), *self._garbage_note(), Change("progress"),
                Change("status"), Change("finished")]

    def _counts_status(self) -> None:
        if self.total and not self.busy:  # a phase's text (e.g. starting the emulator) wins
            self.status_text = strings_t("gui_run_counts", done=self.done, total=self.total,
                                         failed=self.failed)
