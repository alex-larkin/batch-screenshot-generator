# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""Command line: generate, apks, check.

Exit codes: 0 all OK; 1 some failures; 2 config or settings error; 3 project locked;
4 internal error (unexpected exception; see the run log); 130 cancelled with Ctrl+C.
"""

import argparse
import json
import logging
import signal
import sys
import threading
from pathlib import Path

from bsg import strings_t
from bsg.apks import pick_newest, scan_folder
from bsg.config import ConfigError, load_project, shot_spec
from bsg.pipeline import Selection, run, validate_templates
from bsg.runlog import LockError, project_lock, start_run_log, stop_run_log
from bsg.settings import SettingsError, load_settings, tool_path

_log = logging.getLogger(__name__)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="bsg", description="Batch Screenshot Generator",
        epilog="Exit codes: 0 OK; 1 some jobs failed; 2 config or settings error; "
               "3 project locked; 4 internal error (see the run log); 130 cancelled.")
    sub = p.add_subparsers(dest="command", required=True)
    g = sub.add_parser("generate", help="capture and compose stale screenshots")
    g.add_argument("project_dir", type=Path)
    g.add_argument("--set", dest="sets", action="append", metavar="NAME")
    g.add_argument("--app", dest="apps", action="append", metavar="CODE")
    g.add_argument("--shot", dest="shots", action="append", type=int, metavar="NN")
    g.add_argument("--cell", dest="cells", action="append", metavar="SET:CODE:DEVICE:NN",
                   help="one exact shot (repeatable); not combinable with --set/--app/--shot")
    g.add_argument("--recapture", action="store_true")
    g.add_argument("--json-progress", action="store_true")
    g.add_argument("--force-unlock", action="store_true")
    a = sub.add_parser("apks", help="list the newest APK of each package in a folder")
    a.add_argument("folder", type=Path)
    c = sub.add_parser("check", help="validate project.yaml only")
    c.add_argument("project_dir", type=Path)
    return p


def _err(text: str) -> None:
    print(text, file=sys.stderr)


def _config_error(e: ConfigError) -> int:
    where = f" [{e.where}]" if e.where else ""
    _err(f"{e}{where}")
    return 2


# ---------------------------------------------------------------- check

def _cmd_check(args) -> int:
    try:
        project = load_project(args.project_dir)
        validate_templates(project)
    except ConfigError as e:
        return _config_error(e)
    print(strings_t("cli_check_ok", name=project.name))
    print(strings_t("cli_check_apps", count=len(project.apps),
                    names=", ".join(a.code for a in project.apps)))
    print(strings_t("cli_check_devices", count=len(project.devices),
                    names=", ".join(project.devices)))
    print(strings_t("cli_check_screens", count=len(project.screens),
                    names=", ".join(project.screens)))
    for name, image_set in project.image_sets.items():
        print(strings_t("cli_check_set", name=name, count=len(image_set.shots_raw),
                        devices=", ".join(image_set.devices)))
    return 0


# ---------------------------------------------------------------- apks

def _cmd_apks(args) -> int:
    if not args.folder.is_dir():
        _err(strings_t("error_apk_folder_missing", folder=args.folder))
        return 2
    try:
        settings = load_settings()
        aapt2 = tool_path(settings, "aapt2")
        groups, skipped = scan_folder(args.folder, aapt2, settings.adb_timeout_s)
    except SettingsError as e:
        _err(str(e))
        return 2
    for path, reason in skipped:
        print(strings_t("cli_apk_skipped", file=path.name, reason=reason))
    rows = [(strings_t("cli_apk_col_package"), strings_t("cli_apk_col_file"),
             strings_t("cli_apk_col_version"), strings_t("cli_apk_col_schemes"))]
    for package in sorted(groups):
        info = pick_newest(groups[package])
        rows.append((package, info.path.name, f"{info.version_name} ({info.version_code})",
                     ", ".join(info.schemes)))
    widths = [max(len(r[i]) for r in rows) for i in range(4)]
    for r in rows:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip())
    return 0


# ---------------------------------------------------------------- generate

class _Printer:
    """Turns pipeline progress events into stdout lines (JSON or translated text).

    In JSON mode the pipeline's own `run_end` is held back and the CLI writes the single
    final `run_end` (with `exit_code` and an optional `error`) from `end()`, so every exit
    path ends the stream the same way. `out` is the real stdout, kept apart from
    `sys.stdout` (which is redirected to stderr in JSON mode)."""

    def __init__(self, project, as_json: bool, out=None):
        self.project = project
        self.as_json = as_json
        self.out = out if out is not None else sys.stdout
        self.done = 0
        self.failed = 0
        self.cancelled = False
        self.error: str | None = None
        self._ended = False

    def _slug(self, e: dict) -> str:
        try:
            return shot_spec(self.project.image_sets[e["set"]], e["nn"], e["app"],
                             e["device"]).slug
        except (AttributeError, KeyError, ConfigError, ValueError):
            return e.get("set", "")

    def _write(self, e: dict) -> None:
        print(json.dumps(e, ensure_ascii=False), file=self.out, flush=True)

    def end(self, exit_code: int) -> None:
        """Write the final run_end once (JSON mode only)."""
        if not self.as_json or self._ended:
            return
        self._ended = True
        e = {"event": "run_end", "done": self.done, "failed": self.failed,
             "cancelled": self.cancelled or exit_code == 130, "exit_code": exit_code}
        if self.error:
            e["error"] = self.error
        try:
            self._write(e)
        except OSError as ex:  # the reader closed the pipe: never mask the real exit code
            _log.warning("Could not write run_end: %s", ex)

    def __call__(self, e: dict) -> None:
        kind = e.get("event")
        if kind in ("capture", "shot"):
            if e.get("status") == "ok":
                self.done += 1
            else:
                self.failed += 1
        elif kind == "run_end":
            self.done, self.failed = e["done"], e["failed"]
            self.cancelled = e["cancelled"]
        if self.as_json:
            if kind != "run_end":
                self._write(e)
            return
        if kind == "run_start":
            line = strings_t("cli_run_start", captures=e["captures"], shots=e["shots"])
        elif kind == "capture":
            line = strings_t("cli_capture_ok" if e["status"] == "ok" else "cli_capture_failed",
                             app=e["app"], device=e["device"], screen=e["screen"],
                             error=e.get("error", ""))
        elif kind == "shot":
            line = strings_t("cli_shot_ok" if e["status"] == "ok" else "cli_shot_failed",
                             app=e["app"], device=e["device"], nn=f"{e['nn']:02d}",
                             slug=self._slug(e), error=e.get("error", ""))
        elif kind == "warning":
            line = strings_t("cli_warning", message=e["message"])
        else:
            return  # run_end is reported by the summary; phase events are for the GUI
        print(line, flush=True)


def _parse_cell(text: str) -> tuple[str, str, str, int]:
    parts = text.split(":")
    if len(parts) != 4 or not all(p.strip() for p in parts):
        raise ConfigError(strings_t("error_cli_bad_cell", value=text))
    if not (parts[3].isascii() and parts[3].isdigit()):  # no "+2", " 2" or "-1"
        raise ConfigError(strings_t("error_cli_bad_cell", value=text))
    nn = int(parts[3])
    return parts[0], parts[1], parts[2], nn


def _selection(args, project) -> Selection:
    if args.cells and (args.sets or args.apps or args.shots):
        raise ConfigError(strings_t("error_cli_cell_conflict"))
    for kind, wanted, known in (("image set", args.sets, project.image_sets),
                                ("app code", args.apps, {a.code for a in project.apps})):
        for name in wanted or []:
            if name not in known:
                raise ConfigError(strings_t("error_cli_unknown_name", kind=kind, name=name))
    cells = None
    if args.cells:
        cells = {_parse_cell(text) for text in args.cells}
        codes = {a.code for a in project.apps}
        for set_name, code, device, nn in cells:
            for kind, name, known in (("image set", set_name, project.image_sets),
                                      ("app code", code, codes),
                                      ("device", device, project.devices)):
                if name not in known:
                    raise ConfigError(strings_t("error_cli_unknown_name", kind=kind, name=name))
            image_set = project.image_sets[set_name]
            if device not in image_set.devices:
                raise ConfigError(strings_t("error_cli_unknown_name",
                                            kind=f"device in image set '{set_name}'", name=device))
            if not 1 <= nn <= len(image_set.shots_raw):
                raise ConfigError(strings_t("error_cli_bad_cell",
                                            value=f"{set_name}:{code}:{device}:{nn}"))
    return Selection(set(args.sets) if args.sets else None,
                     set(args.apps) if args.apps else None,
                     set(args.shots) if args.shots else None,
                     args.recapture, cells)


def make_sigint_handler(cancel: threading.Event):
    """First Ctrl+C asks the run to stop after the current job; the second quits at once."""
    def on_sigint(_sig, _frame):
        if cancel.is_set():
            raise SystemExit(130)
        cancel.set()
        _err(strings_t("cli_cancelling"))
    return on_sigint


def start_stdin_cancel_listener(cancel: threading.Event, stream=None) -> threading.Thread:
    """JSON mode: a daemon thread reads lines from stdin; a `cancel` line is the same as the
    first Ctrl+C. End of input (or an unreadable stdin) just ends the thread; it never cancels."""
    source = stream if stream is not None else sys.stdin

    def listen() -> None:
        try:
            for line in source:
                if line.strip().lower() == "cancel":
                    _log.info("Cancel requested on stdin")
                    cancel.set()
                    _err(strings_t("cli_cancelling"))
        except (OSError, ValueError) as e:  # closed or unreadable stdin: nothing to listen to
            _log.debug("Stdin cancel listener stopped: %s", e)

    thread = threading.Thread(target=listen, name="bsg-stdin-cancel", daemon=True)
    thread.start()
    return thread


def _cmd_generate(args) -> int:
    """Run `generate`. In JSON mode stdout carries events only: sys.stdout is pointed at
    stderr for the whole run (so a stray print from any library cannot corrupt the
    stream) and events go to the real stdout, ending with exactly one run_end."""
    real_stdout = sys.stdout
    if args.json_progress:
        sys.stdout = sys.stderr
    printer = _Printer(None, args.json_progress, real_stdout)
    code = 4
    try:
        code = _generate(args, printer)
        return code
    except SystemExit as e:
        code = 0 if e.code is None else e.code if isinstance(e.code, int) else 4
        raise
    finally:
        printer.end(code)
        sys.stdout = real_stdout


def _generate(args, printer: _Printer) -> int:
    try:
        settings = load_settings()
        project = load_project(args.project_dir, settings)
        printer.project = project
        validate_templates(project)  # before the lock, the APK scan and any rotation
        selection = _selection(args, project)
    except SettingsError as e:
        printer.error = str(e)
        _err(str(e))
        return 2
    except ConfigError as e:
        printer.error = str(e)
        return _config_error(e)

    cancel = threading.Event()
    if args.json_progress:
        start_stdin_cancel_listener(cancel)
    try:
        old = signal.signal(signal.SIGINT, make_sigint_handler(cancel))
    except ValueError:  # not the main thread
        old = None
    try:
        with project_lock(project.dir, force=args.force_unlock):
            start_run_log(project.dir)
            try:
                _log.info("Starting generate %s", project.name)
                try:
                    summary = run(project, settings, selection, printer, cancel)
                except (SettingsError, ConfigError):
                    _log.error("Failed generate %s", project.name)
                    raise
                except Exception as e:  # noqa: BLE001 - last resort: report, log, exit 4
                    _log.exception("Failed generate %s", project.name)
                    _err(strings_t("error_internal", detail=f"{type(e).__name__}: {e}",
                                   log=project.dir / "logs"))
                    printer.error = f"{type(e).__name__}: {e}"
                    return 4
                _log.info("Completed generate %s", project.name)
            finally:
                stop_run_log()
    except LockError as e:
        printer.error = str(e)
        _err(str(e))
        return 3
    except SettingsError as e:
        printer.error = str(e)
        _err(str(e))
        return 2
    except ConfigError as e:
        printer.error = str(e)
        return _config_error(e)
    finally:
        if old is not None:
            signal.signal(signal.SIGINT, old)

    if not args.json_progress:
        print(strings_t("cli_summary", done=summary.done, failed=len(summary.failed),
                        warnings=len(summary.warnings), folder=project.dir / "output"))
        if summary.failed:
            print(strings_t("cli_summary_failures"))
            for f in summary.failed:
                print("  " + f)
        if summary.cancelled:
            print(strings_t("cli_summary_cancelled"))
    if summary.cancelled:
        return 130
    return 1 if summary.failed else 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        args = _parser().parse_args(argv)
    except SystemExit as e:
        if e.code not in (0, None) and "--json-progress" in (sys.argv[1:] if argv is None else argv):
            printer = _Printer(None, True, sys.stdout)
            printer.error = strings_t("error_cli_bad_arguments")
            printer.end(2)
        raise
    return {"generate": _cmd_generate, "apks": _cmd_apks, "check": _cmd_check}[args.command](args)
