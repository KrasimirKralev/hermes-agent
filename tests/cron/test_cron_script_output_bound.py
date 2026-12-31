"""A cron script that prints without end costs bounded memory. Real subprocesses, no mocks."""

import threading

import pytest

from cron import scheduler, scheduler_script
from cron.scheduler_prompt import _parse_wake_gate

pytestmark = pytest.mark.platforms("posix")

_KEPT = 1 << 20


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.setattr(scheduler_script, "_MAX_SCRIPT_OUTPUT_BYTES", _KEPT, raising=False)
    (tmp_path / "scripts").mkdir()

    def _run(body: str, timeout: int = 60):
        (tmp_path / "scripts" / "job.py").write_text("import subprocess, sys\n" + body, encoding="utf-8")
        monkeypatch.setattr(scheduler, "_SCRIPT_TIMEOUT", timeout)
        return scheduler_script._run_job_script("job.py")

    return _run


def test_a_noisy_script_runs_to_its_end_and_keeps_its_start_and_its_wake_gate(run, tmp_path):
    ok, output = run("print('first line')\nfor _ in range(4096): print('x' * 2047)\n"
                     f"open({str(tmp_path / 'finished')!r}, 'w').close()\nprint('{{\"wakeAgent\": false}}')\n")

    assert ok and (tmp_path / "finished").exists()
    assert len(output) < 2 * _KEPT
    assert output.startswith("first line\n") and "left out" in output
    assert _parse_wake_gate(output) is False


def test_a_secret_across_the_cut_is_not_shown_in_part(run):
    secret = "ghp_" + "Q7vR2kLmN8pXcT4wZsBd" * 2
    for shift in range(0, len(secret), 5):
        ok, output = run(f"sys.stdout.write('a ' * {(_KEPT - 40 + shift) // 2} + {secret!r} + ' b' * {_KEPT})\n")
        assert ok
        assert not [n for n in range(8, len(secret)) if secret[:n] in output]


def test_a_timed_out_script_leaves_no_reader_behind(run):
    before = set(threading.enumerate())
    # Its parent is gone, so killing the script's tree does not reach it and the pipes stay held.
    sleeper = ("import subprocess, sys; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],"
               " start_new_session=True)")
    ok, output = run(f"subprocess.run([sys.executable, '-c', {sleeper!r}])\nwhile True: print('tick')\n", timeout=2)

    assert not ok and "timed out after 2s" in output
    assert not [t.name for t in set(threading.enumerate()) - before if t.is_alive()]
