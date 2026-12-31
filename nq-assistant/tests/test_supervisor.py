"""Real processes: start, single instance, crash recovery, hang recovery, stop."""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def nqa(env, *a, **kw):
    return subprocess.Popen([sys.executable, "-m", "nqa", *a], env=env, cwd=ROOT,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)


def health(env):
    out = subprocess.run([sys.executable, "-c", "from nqa.supervisor import health; import json;"
                          "print(json.dumps(health()))"], env=env, cwd=ROOT, capture_output=True)
    return json.loads(out.stdout)


def wait_health(env, not_pid=None, s=25):
    end = time.monotonic() + s
    while time.monotonic() < end:
        h = health(env)
        if h and h["pid"] != not_pid:
            return h
        time.sleep(0.2)
    raise AssertionError("app is not healthy")


@pytest.fixture
def env(tmp_path, unused_tcp_port):
    d = tmp_path / "data"
    d.mkdir(exist_ok=True)
    (d / "settings.json").write_text(json.dumps({
        "server": {"port": unused_tcp_port}, "notify": {"desktop": False, "sound": False}}))
    return os.environ | {"NQA_DATA_DIR": str(d), "NQA_NO_BROWSER": "1"}


def test_crash_recovery_single_instance_and_stop(env):
    sup = nqa(env, "supervise")
    try:
        first = wait_health(env)
        assert nqa(env, "supervise").wait(10) == 0, "a second copy must leave at once"
        assert wait_health(env)["pid"] == first["pid"]
        assert nqa(env, "open").wait(15) == 0       # already running: nothing new starts
        os.kill(first["pid"], signal.SIGTERM if sys.platform == "win32" else signal.SIGKILL)
        assert wait_health(env, first["pid"])["pid"] != first["pid"]
        assert nqa(env, "stop").wait(20) == 0
        assert sup.wait(15) == 0 and health(env) is None
        # The schedule must not undo a manual stop on the same day, but the launcher may.
        assert nqa(env, "supervise", "--scheduled").wait(10) == 0 and health(env) is None
        assert nqa(env, "open").wait(45) == 0 and wait_health(env)
        assert nqa(env, "stop").wait(20) == 0
    finally:
        if sup.poll() is None:
            sup.kill()
    log = (Path(env["NQA_DATA_DIR"]) / "logs" / "supervisor.log").read_text()
    assert "app failed" in log and "already running" in log


@pytest.mark.skipif(sys.platform == "win32", reason="needs SIGSTOP")
def test_a_frozen_app_is_replaced(env):
    sup = nqa(env, "supervise")
    try:
        first = wait_health(env)
        time.sleep(1)
        env2 = env  # noqa: F841
        os.kill(first["pid"], signal.SIGSTOP)
        assert wait_health(env, first["pid"], 75)["pid"] != first["pid"]
        assert nqa(env, "stop").wait(20) == 0 and sup.wait(15) == 0
    finally:
        if sup.poll() is None:
            sup.kill()
