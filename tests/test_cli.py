# Written by Claude (Claude Sonnet 5.5) on 25 Nov, 2026, for Alex Larkin.
# Copyright © 2026 SIL Global
# SPDX-License-Identifier: MIT
"""CLI tests: pipeline.run is monkeypatched, so no emulator or aapt2 is needed."""

import json
import os
import socket

import pytest
import yaml

from bsg import cli
from bsg.pipeline import RunSummary
from bsg.runlog import LOCK_FILE, LockError, pid_alive, project_lock
from bsg.settings import Settings

PROJECT = {
    "project": {"name": "Demo", "apk_folder": "apks"},
    "apps": [{"code": "QUR", "order": 1, "name": "Q1", "package": "org.x.qur", "apk": "qur-*.apk"}],
    "devices": {"phone": {"avd": "BSG_Phone_API36", "orientation": "portrait"}},
    "screens": {"home": {"steps": []}},
    "image_sets": {"onboarding": {
        "devices": ["phone"], "naming": "{order}.{code}-{nn}-{slug}", "export": {"format": "png"},
        "shots": [{"slug": "uno", "screen": "home"}, {"slug": "dos", "screen": "home"}],
    }},
}


@pytest.fixture()
def proj(tmp_path, monkeypatch):
    d = tmp_path / "proj"
    d.mkdir()
    (d / "project.yaml").write_text(yaml.safe_dump(PROJECT), encoding="utf-8")
    monkeypatch.setattr(cli, "load_settings", lambda: Settings(None, tmp_path))
    return d


def fake_run(events, summary=None):
    def run(project, settings, selection, progress, cancel):
        import logging
        log = logging.getLogger("bsg.pipeline")
        log.info("Starting run of %s", project.name)
        for e in events:
            progress(e)
        log.info("Completed run of %s", project.name)
        return summary or RunSummary(done=1)
    return run


EVENTS = [
    {"event": "run_start", "captures": 0, "shots": 1},
    {"event": "shot", "set": "onboarding", "app": "QUR", "device": "phone", "nn": 2,
     "status": "ok", "path": "x.png"},
    {"event": "run_end", "done": 1, "failed": 0, "cancelled": False},
]


def test_check_reports_config_error_exit_2(tmp_path, capsys):
    d = tmp_path / "bad"
    d.mkdir()
    bad = dict(PROJECT, devices={"phone": {"avd": "A", "orientation": "sideways"}})
    (d / "project.yaml").write_text(yaml.safe_dump(bad), encoding="utf-8")
    assert cli.main(["check", str(d)]) == 2
    out = capsys.readouterr()
    assert "devices.phone" in out.out + out.err


def test_check_ok_lists_contents(proj, capsys):
    assert cli.main(["check", str(proj)]) == 0
    out = capsys.readouterr().out
    assert "QUR" in out and "onboarding" in out and "2 shot" in out


def test_generate_json_progress_lines_parse(proj, monkeypatch, capsys):
    monkeypatch.setattr(cli, "run", fake_run(EVENTS))
    assert cli.main(["generate", str(proj), "--json-progress"]) == 0
    lines = capsys.readouterr().out.splitlines()
    parsed = [json.loads(line) for line in lines]
    assert len(parsed) == 3 and parsed[-1]["event"] == "run_end"


def test_generate_human_output_and_exit_1_on_failure(proj, monkeypatch, capsys):
    summary = RunSummary(done=0, failed=["boom detail"])
    monkeypatch.setattr(cli, "run", fake_run(EVENTS, summary))
    assert cli.main(["generate", str(proj)]) == 1
    out = capsys.readouterr().out
    assert "✓ QUR phone 02 dos" in out and "boom detail" in out and "output" in out


def test_generate_cancelled_exits_130(proj, monkeypatch):
    monkeypatch.setattr(cli, "run", fake_run(EVENTS, RunSummary(done=0, cancelled=True)))
    assert cli.main(["generate", str(proj)]) == 130


def test_generate_unknown_set_exits_2(proj, capsys):
    assert cli.main(["generate", str(proj), "--set", "nope"]) == 2
    assert "nope" in capsys.readouterr().err


def test_run_log_has_starting_completed_pairs(proj, monkeypatch):
    monkeypatch.setattr(cli, "run", fake_run(EVENTS))
    cli.main(["generate", str(proj), "--json-progress"])
    (log,) = (proj / "logs").glob("run-*.log")
    text = log.read_text(encoding="utf-8")
    assert "Starting generate Demo" in text and "Completed generate Demo" in text
    assert "Starting run of Demo" in text and "Completed run of Demo" in text


def _write_lock(proj, **kw):
    data = {"user": "someone", "machine": "OTHER", "pid": 1, "started": "2026-01-01T00:00:00"}
    data.update(kw)
    (proj / LOCK_FILE).write_text(json.dumps(data), encoding="utf-8")


def test_lock_held_by_other_machine_exits_3(proj, monkeypatch, capsys):
    monkeypatch.setattr(cli, "run", fake_run(EVENTS))
    _write_lock(proj)
    assert cli.main(["generate", str(proj)]) == 3
    assert "someone" in capsys.readouterr().err
    assert (proj / LOCK_FILE).exists()  # not ours to remove


def test_force_unlock_takes_over(proj, monkeypatch):
    monkeypatch.setattr(cli, "run", fake_run(EVENTS))
    _write_lock(proj)
    assert cli.main(["generate", str(proj), "--force-unlock"]) == 0
    assert not (proj / LOCK_FILE).exists()


def test_lock_removed_after_run(proj, monkeypatch):
    seen = {}

    def run(project, *a, **k):
        seen["locked"] = (project.dir / LOCK_FILE).exists()
        return RunSummary(done=0)

    monkeypatch.setattr(cli, "run", run)
    assert cli.main(["generate", str(proj)]) == 0
    assert seen["locked"] and not (proj / LOCK_FILE).exists()


def test_lock_removed_after_exception(tmp_path):
    with pytest.raises(RuntimeError):
        with project_lock(tmp_path):
            raise RuntimeError
    assert not (tmp_path / LOCK_FILE).exists()


def test_same_user_live_pid_is_locked(tmp_path):
    import getpass
    _write_lock(tmp_path, user=getpass.getuser(), machine=socket.gethostname(), pid=os.getpid())
    with pytest.raises(LockError):
        with project_lock(tmp_path):
            pass


def test_same_user_dead_pid_is_stale_and_replaced(tmp_path):
    import getpass
    _write_lock(tmp_path, user=getpass.getuser(), machine=socket.gethostname(), pid=2**22 + 12345)
    with project_lock(tmp_path):
        assert json.loads((tmp_path / LOCK_FILE).read_text())["pid"] == os.getpid()


def test_pid_alive():
    assert pid_alive(os.getpid())
    assert not pid_alive(2**22 + 12345)


# ---------------------------------------------------------------- fix round 1

def test_lock_replaced_by_other_holder_survives_our_exit(tmp_path):
    with project_lock(tmp_path):
        _write_lock(tmp_path, user="other", machine="M2", pid=1, started="2030-01-01T00:00:00")
    assert json.loads((tmp_path / LOCK_FILE).read_text())["user"] == "other"


def test_stale_lock_is_replaced_and_then_held_exclusively(tmp_path):
    import getpass
    _write_lock(tmp_path, user=getpass.getuser(), machine=socket.gethostname(), pid=2**22 + 12345)
    with project_lock(tmp_path):
        assert json.loads((tmp_path / LOCK_FILE).read_text())["pid"] == os.getpid()
        with pytest.raises(LockError):
            with project_lock(tmp_path):
                pass
        # the failed second attempt must not have removed our lock
        assert (tmp_path / LOCK_FILE).exists()
    assert not (tmp_path / LOCK_FILE).exists()


def test_stale_lock_changed_before_removal_is_not_deleted(tmp_path, monkeypatch):
    import getpass
    from bsg import runlog
    _write_lock(tmp_path, user=getpass.getuser(), machine=socket.gethostname(), pid=2**22 + 12345)
    real = runlog.pid_alive

    def alive_then_swap(pid):
        # another process wins the race to take the stale lock while we are deciding
        _write_lock(tmp_path, user="winner", machine="M3", pid=os.getpid(),
                    started="2031-01-01T00:00:00")
        return real(pid)

    monkeypatch.setattr(runlog, "pid_alive", alive_then_swap)
    with pytest.raises(LockError):
        with project_lock(tmp_path):
            pass
    assert json.loads((tmp_path / LOCK_FILE).read_text())["user"] == "winner"


def test_unexpected_exception_exits_4_with_run_end_error(proj, monkeypatch, capsys):
    def boom(*a, **k):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(cli, "run", boom)
    assert cli.main(["generate", str(proj), "--json-progress"]) == 4
    out = capsys.readouterr()
    last = json.loads(out.out.splitlines()[-1])
    assert last["event"] == "run_end" and "kaboom" in last["error"] and last["cancelled"] is False
    assert "kaboom" in out.err
    assert not (proj / LOCK_FILE).exists()
    (log,) = (proj / "logs").glob("run-*.log")
    text = log.read_text(encoding="utf-8")
    assert "Traceback" in text and "RuntimeError: kaboom" in text
    assert "Failed generate Demo" in text and "Completed generate Demo" not in text


def test_unexpected_exception_human_mode_exits_4(proj, monkeypatch, capsys):
    monkeypatch.setattr(cli, "run", lambda *a, **k: (_ for _ in ()).throw(ValueError("x1")))
    assert cli.main(["generate", str(proj)]) == 4
    assert "x1" in capsys.readouterr().err


def test_apks_missing_folder_exits_2(tmp_path, capsys):
    assert cli.main(["apks", str(tmp_path / "nope")]) == 2
    out = capsys.readouterr()
    assert "nope" in out.err and out.out == ""


def test_sigint_handler_first_sets_cancel_second_exits_130(capsys):
    import threading
    cancel = threading.Event()
    handler = cli.make_sigint_handler(cancel)
    handler(2, None)
    assert cancel.is_set()
    with pytest.raises(SystemExit) as exc:
        handler(2, None)
    assert exc.value.code == 130


# ---------------------------------------------------------------- final fix wave

def test_lock_release_permission_error_is_a_warning_not_a_traceback(tmp_path, monkeypatch, caplog):
    import logging
    from pathlib import Path
    real_unlink = Path.unlink

    def locked(self, missing_ok=False):
        if self.name == LOCK_FILE:
            raise PermissionError(13, "locked by Dropbox", str(self))
        return real_unlink(self, missing_ok=missing_ok)

    with caplog.at_level(logging.WARNING, logger="bsg"):
        with project_lock(tmp_path):
            monkeypatch.setattr(Path, "unlink", locked)
    assert any(r.levelno == logging.WARNING and "lock" in r.getMessage().lower()
               for r in caplog.records)


def test_generate_exit_code_unchanged_when_lock_release_fails(proj, monkeypatch):
    from pathlib import Path
    real_unlink = Path.unlink

    def run(project, *a, **k):
        def locked(self, missing_ok=False):
            if self.name == LOCK_FILE:
                raise PermissionError(13, "locked by Dropbox", str(self))
            return real_unlink(self, missing_ok=missing_ok)
        monkeypatch.setattr(Path, "unlink", locked)
        return RunSummary(done=1)

    monkeypatch.setattr(cli, "run", run)
    assert cli.main(["generate", str(proj)]) == 0


def _bad_template_project(proj, **changes):
    data = json.loads(json.dumps(PROJECT))
    for path, value in changes.items():
        target = data
        *parents, last = path.split(".")
        for key in parents:
            target = target[int(key)] if isinstance(target, list) else target[key]
        target[last] = value
    (proj / "project.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")


@pytest.mark.parametrize("changes, where", [
    ({"image_sets.onboarding.naming": "{order}-{bogus}"}, "image_sets.onboarding.naming"),
    ({"image_sets.onboarding.raw_naming": "{nope}_raw"}, "image_sets.onboarding.raw_naming"),
    ({"apps.0.scheme": "demo", "screens.home.steps": [{"deep_link": "{scheme}://x/{wrong}"}]},
     "screens.home.steps[0]"),
    ({"apps.0.scheme": "demo", "screens.home.steps": [{"launch": None}, {"deep_link": "{scheme}://{slug}"}]},
     "screens.home.steps[1]"),
])
def test_check_expands_every_template(proj, capsys, changes, where):
    _bad_template_project(proj, **changes)
    assert cli.main(["check", str(proj)]) == 2
    err = capsys.readouterr().err
    assert where in err


def test_generate_validates_templates_before_running(proj, monkeypatch, capsys):
    called = []
    monkeypatch.setattr(cli, "run", lambda *a, **k: called.append(1) or RunSummary(done=0))
    _bad_template_project(proj, **{"image_sets.onboarding.naming": "{order}-{bogus}"})
    assert cli.main(["generate", str(proj)]) == 2
    assert called == [] and "bogus" in capsys.readouterr().err


def test_check_accepts_valid_deep_link(proj, capsys):
    _bad_template_project(proj, **{"apps.0.scheme": "demo",
                                   "screens.home.steps": [{"deep_link": "{scheme}://{code}/{order}"}]})
    assert cli.main(["check", str(proj)]) == 0


# ---------------------------------------------------------------- worker protocol (Plan 2, Task 2)

def _events(out: str) -> list[dict]:
    return [json.loads(line) for line in out.splitlines()]


def test_run_end_on_exit_2_and_3(proj, monkeypatch, capsys):
    monkeypatch.setattr(cli, "run", fake_run(EVENTS))
    assert cli.main(["generate", str(proj), "--json-progress", "--set", "nope"]) == 2
    out = capsys.readouterr()
    (end,) = _events(out.out)
    assert end["event"] == "run_end" and end["exit_code"] == 2 and "nope" in end["error"]
    assert end["done"] == 0 and end["cancelled"] is False

    _write_lock(proj)
    assert cli.main(["generate", str(proj), "--json-progress"]) == 3
    (end,) = _events(capsys.readouterr().out)
    assert end["event"] == "run_end" and end["exit_code"] == 3 and "someone" in end["error"]

    monkeypatch.setattr(cli, "load_settings", lambda: (_ for _ in ()).throw(
        cli.SettingsError("no sdk")))
    assert cli.main(["generate", str(proj), "--json-progress"]) == 2
    (end,) = _events(capsys.readouterr().out)
    assert end["exit_code"] == 2 and end["error"] == "no sdk"


def test_run_end_has_exit_code_on_normal_paths_and_is_emitted_once(proj, monkeypatch, capsys):
    monkeypatch.setattr(cli, "run", fake_run(EVENTS, RunSummary(done=1, failed=["x"])))
    assert cli.main(["generate", str(proj), "--json-progress"]) == 1
    ends = [e for e in _events(capsys.readouterr().out) if e["event"] == "run_end"]
    assert len(ends) == 1 and ends[0]["exit_code"] == 1 and ends[0]["done"] == 1


def test_exit_4_run_end_reports_real_done_count(proj, monkeypatch, capsys):
    def run(project, settings, selection, progress, cancel):
        progress({"event": "capture", "app": "QUR", "device": "phone", "screen": "home",
                  "status": "ok"})
        progress(EVENTS[1])
        raise RuntimeError("kaboom")

    monkeypatch.setattr(cli, "run", run)
    assert cli.main(["generate", str(proj), "--json-progress"]) == 4
    end = _events(capsys.readouterr().out)[-1]
    assert end["event"] == "run_end" and end["exit_code"] == 4
    assert end["done"] == 2 and "kaboom" in end["error"]


def test_stdin_cancel_sets_cancel(monkeypatch):
    import io
    import threading
    cancel = threading.Event()
    thread = cli.start_stdin_cancel_listener(cancel, io.StringIO("hello\ncancel\n"))
    thread.join(timeout=5)
    assert cancel.is_set() and thread.daemon


def test_stdin_eof_is_ignored():
    import io
    import threading
    cancel = threading.Event()
    thread = cli.start_stdin_cancel_listener(cancel, io.StringIO(""))
    thread.join(timeout=5)
    assert not cancel.is_set() and not thread.is_alive()


def test_stdin_cancel_reaches_the_run(proj, monkeypatch, capsys):
    import io

    def run(project, settings, selection, progress, cancel):
        assert cancel.wait(5)
        return RunSummary(done=0, cancelled=True)

    monkeypatch.setattr(cli, "run", run)
    monkeypatch.setattr("sys.stdin", io.StringIO("cancel\n"))
    assert cli.main(["generate", str(proj), "--json-progress"]) == 130
    assert _events(capsys.readouterr().out)[-1]["cancelled"] is True


def test_stdout_is_pure_json_even_if_library_prints(proj, monkeypatch, capsys):
    import sys

    def run(project, settings, selection, progress, cancel):
        print("library chatter on stdout")
        progress(EVENTS[0])
        print("more chatter")
        return RunSummary(done=0)

    monkeypatch.setattr(cli, "run", run)
    real = sys.stdout
    assert cli.main(["generate", str(proj), "--json-progress"]) == 0
    assert sys.stdout is real  # restored
    out = capsys.readouterr()
    assert [e["event"] for e in _events(out.out)] == ["run_start", "run_end"]
    assert "library chatter on stdout" in out.err


def test_cell_selection_parsed_into_selection(proj, monkeypatch):
    seen = {}

    def run(project, settings, selection, progress, cancel):
        seen["sel"] = selection
        return RunSummary(done=0)

    monkeypatch.setattr(cli, "run", run)
    assert cli.main(["generate", str(proj), "--cell", "onboarding:QUR:phone:02",
                     "--cell", "onboarding:QUR:phone:1"]) == 0
    assert seen["sel"].cells == {("onboarding", "QUR", "phone", 2),
                                 ("onboarding", "QUR", "phone", 1)}


@pytest.mark.parametrize("extra", [["--app", "QUR"], ["--set", "onboarding"], ["--shot", "1"]])
def test_cell_and_app_flags_conflict_exit_2(proj, monkeypatch, capsys, extra):
    monkeypatch.setattr(cli, "run", fake_run(EVENTS))
    assert cli.main(["generate", str(proj), "--cell", "onboarding:QUR:phone:01", *extra]) == 2
    assert "--cell" in capsys.readouterr().err


@pytest.mark.parametrize("cell", ["onboarding:QUR:phone", "a:b:c:d", "onboarding:QUR:phone:1:2",
                                  "nope:QUR:phone:1", "onboarding:ZZZ:phone:1",
                                  "onboarding:QUR:watch:1"])
def test_malformed_or_unknown_cell_exits_2(proj, monkeypatch, capsys, cell):
    monkeypatch.setattr(cli, "run", fake_run(EVENTS))
    assert cli.main(["generate", str(proj), "--cell", cell]) == 2
    assert capsys.readouterr().err.strip()


def test_argparse_failure_in_json_mode_emits_run_end_exit_2(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["generate", "somewhere", "--shot", "abc", "--json-progress"])
    assert exc.value.code == 2
    out = capsys.readouterr()
    (end,) = _events(out.out)
    assert end["event"] == "run_end" and end["exit_code"] == 2 and end["error"]
    assert out.err.strip()  # argparse's own message is kept


def test_argparse_failure_without_json_mode_prints_no_event(capsys):
    with pytest.raises(SystemExit):
        cli.main(["generate", "somewhere", "--shot", "abc"])
    assert capsys.readouterr().out == ""


def test_run_end_write_to_closed_pipe_does_not_mask_exit_code(proj, monkeypatch):
    class Broken:
        def write(self, text):
            raise BrokenPipeError("pipe closed")

        def flush(self):
            raise BrokenPipeError("pipe closed")

    monkeypatch.setattr(cli, "run", fake_run([]))
    monkeypatch.setattr("sys.stdout", Broken())
    assert cli.main(["generate", str(proj), "--json-progress"]) == 0


def test_system_exit_none_maps_to_exit_code_0(proj, monkeypatch, capsys):
    monkeypatch.setattr(cli, "run", lambda *a, **k: (_ for _ in ()).throw(SystemExit(None)))
    with pytest.raises(SystemExit):
        cli.main(["generate", str(proj), "--json-progress"])
    assert _events(capsys.readouterr().out)[-1]["exit_code"] == 0


@pytest.mark.parametrize("cell", ["onboarding:QUR:phone:+2", "onboarding:QUR:phone: 2",
                                  "onboarding:QUR:phone:-1", "onboarding:QUR:phone:0",
                                  "onboarding:QUR:phone:3"])
def test_cell_nn_must_be_plain_positive_integer_within_shot_count(proj, monkeypatch, capsys, cell):
    monkeypatch.setattr(cli, "run", fake_run(EVENTS))
    assert cli.main(["generate", str(proj), "--cell", cell]) == 2
    assert "--cell" in capsys.readouterr().err


def test_cell_device_must_belong_to_the_image_set(proj, monkeypatch, capsys):
    data = yaml.safe_load((proj / "project.yaml").read_text(encoding="utf-8"))
    data["devices"]["tablet"] = {"avd": "BSG_Tab", "orientation": "portrait"}
    (proj / "project.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    monkeypatch.setattr(cli, "run", fake_run(EVENTS))
    assert cli.main(["generate", str(proj), "--cell", "onboarding:QUR:tablet:1"]) == 2
    assert "tablet" in capsys.readouterr().err


def test_cell_conflict_is_checked_before_unknown_names(proj, monkeypatch, capsys):
    monkeypatch.setattr(cli, "run", fake_run(EVENTS))
    assert cli.main(["generate", str(proj), "--cell", "onboarding:QUR:phone:1",
                     "--set", "nope"]) == 2
    assert "--cell cannot be combined" in capsys.readouterr().err
