"""Keeps the app alive: starts it, checks its health, restarts it and tells you when it failed."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import subprocess
import sys
import time
import webbrowser
from datetime import date
from pathlib import Path

import httpx

from .config import data_dir, load_settings

log = logging.getLogger("nqa.supervisor")
STARTUP_S, HANG_S = 30, 15
EXIT_FATAL, EXIT_PORT = 3, 4
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def STOP() -> Path:  # noqa: N802
    return data_dir() / "stop.request"


class Lock:
    """Held by the operating system, so it vanishes with the process, however that ends."""

    def __init__(self, name: str) -> None:
        self.f = (data_dir() / name).open("a+b")

    def acquire(self) -> bool:
        try:
            if sys.platform == "win32":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def close(self) -> None:
        self.f.close()


def health() -> dict | None:
    try:
        r = httpx.get(f"http://127.0.0.1:{load_settings().server.port}/api/health", timeout=3,
                      trust_env=False)
        d = r.json()
        return d if d.get("ok") else None
    except (httpx.HTTPError, ValueError):
        return None


def _stopped_file() -> Path:
    return data_dir() / "stopped.txt"


def tell(title: str, body: str) -> None:
    from .notify.dispatcher import Dispatcher

    async def go() -> None:
        cfg = load_settings()
        d = Dispatcher(lambda: cfg.notify, f"http://127.0.0.1:{cfg.server.port}/")
        d.send("error", title, body)
        await d.close()

    try:
        asyncio.run(go())
    except Exception:
        log.exception("could not notify")


def _exe(windowed: bool = True) -> str:
    p = Path(sys.executable)
    if sys.platform == "win32":
        w = p.with_name("pythonw.exe" if windowed else "python.exe")
        return str(w if w.exists() else p)
    return str(p)


def supervise(scheduled: bool = False) -> int:
    from .__main__ import setup_logging
    setup_logging("supervisor")
    lock = Lock("supervisor.lock")
    if not lock.acquire():
        log.info("already running")
        return 0
    if scheduled and _stopped_file().exists() and \
            _stopped_file().read_text() == str(date.today()):
        log.info("you stopped the app today, so the schedule leaves it off")
        lock.close()
        return 0
    _stopped_file().unlink(missing_ok=True)
    STOP().unlink(missing_ok=True)
    child: subprocess.Popen | None = None
    started = last_ok = time.monotonic()
    failures, adopted = 0, None
    if h := health():
        log.info("adopting an app that is already running")
        adopted = h["pid"]
    else:
        child = _spawn()
    try:
        while not STOP().exists():
            time.sleep(1)
            t = time.monotonic()
            if health():
                last_ok = t
                if failures and t - started > 300:
                    failures = 0
                continue
            exited = child is not None and child.poll() is not None
            hung = t - last_ok > HANG_S and t - started > STARTUP_S
            if not exited and not hung:
                continue
            if exited and child.returncode == 0:
                log.info("app was stopped on purpose")
                break
            failures += 1
            why = "it stopped responding" if not exited else \
                f"port {load_settings().server.port} is used by another program" \
                if child.returncode == EXIT_PORT else f"exit code {child.returncode}"
            log.error("app failed: %s (failure %d)", why, failures)
            if failures == 1 or failures % 5 == 0:
                tell("NQ Assistant | MONITORING STOPPED",
                     f"The app failed ({why}) and is being restarted.\nSignals are paused until "
                     "the dashboard shows LIVE.")
            if child and child.poll() is None:
                child.kill()
                child.wait()
            elif adopted:
                with contextlib.suppress(OSError):
                    os.kill(adopted, signal.SIGTERM)
                adopted = None
            time.sleep(min(30, 2 ** min(failures - 1, 5)))
            child, started = _spawn(), time.monotonic()
            last_ok = started
        if child:
            try:
                child.wait(10)
            except subprocess.TimeoutExpired:
                child.kill()
    finally:
        STOP().unlink(missing_ok=True)
        lock.close()
    return 0


def _spawn() -> subprocess.Popen:
    log.info("starting app")
    return subprocess.Popen([_exe(), "-m", "nqa", "run"], creationflags=NO_WINDOW,
                            cwd=Path(__file__).resolve().parents[1])


def open() -> int:  # noqa: A001
    if not health():
        flags = 0x00000008 | 0x00000200 if sys.platform == "win32" else 0  # detached, own group
        subprocess.Popen([_exe(), "-m", "nqa", "supervise"], creationflags=flags, close_fds=True,
                         cwd=Path(__file__).resolve().parents[1], start_new_session=flags == 0,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
        end = time.monotonic() + 45
        while not health():
            if time.monotonic() > end:
                tell("NQ Assistant | DID NOT START", f"See the logs in {data_dir() / 'logs'}")
                return 1
            time.sleep(0.4)
    if os.environ.get("NQA_NO_BROWSER"):
        return 0
    url = f"http://127.0.0.1:{load_settings().server.port}/"
    for root in ("ProgramFiles(x86)", "ProgramFiles"):
        edge = Path(os.environ.get(root, "")) / "Microsoft/Edge/Application/msedge.exe"
        if sys.platform == "win32" and edge.exists():
            subprocess.Popen([str(edge), f"--app={url}", "--window-size=1600,960"],
                             cwd=Path.home())
            return 0
    webbrowser.open(url)
    return 0


def stop() -> int:
    _stopped_file().write_text(str(date.today()))
    STOP().touch()
    end = time.monotonic() + 15
    while health():
        if time.monotonic() > end:
            print("The app did not stop in time.")
            return 1
        time.sleep(0.3)
    lock = Lock("supervisor.lock")          # an update replaces the files, so wait for it too
    while not lock.acquire() and time.monotonic() < end:
        time.sleep(0.3)
    lock.close()
    print("Stopped.")
    return 0


def status() -> int:
    h = health()
    print(f"Running: {h}" if h else "Not running")
    return 0 if h else 1
