"""Command line: python -m nqa <run|supervise|open|stop|status|backtest|import-data>"""
from __future__ import annotations

import argparse
import asyncio
import logging
import logging.handlers
import sys

from .config import data_dir, load_settings


def setup_logging(name: str) -> None:
    folder = data_dir() / "logs"
    folder.mkdir(exist_ok=True)
    h: list[logging.Handler] = [logging.handlers.RotatingFileHandler(
        folder / f"{name}.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")]
    if sys.stderr is not None:              # pythonw has no console
        h.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=h, force=True,
                        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s")
    # These log full request URLs, and a Discord webhook URL is a secret.
    for noisy in ("httpx", "httpx2", "httpcore", "databento"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def keep_awake() -> None:
    """Reset Windows' idle timer so the PC does not sleep mid-session."""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x00000001)


async def serve() -> int:
    import uvicorn

    from .server import create_app
    from .supervisor import EXIT_FATAL, EXIT_PORT, STOP
    STOP().unlink(missing_ok=True)
    cfg = load_settings()
    app = create_app(cfg)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=cfg.server.port,
                                           log_config=None, access_log=False,
                                           timeout_graceful_shutdown=3))
    code = 0

    def fatal() -> None:
        nonlocal code
        code, server.should_exit = EXIT_FATAL, True

    app.state.on_fatal = fatal

    async def housekeeping() -> None:
        n = 0
        while not server.should_exit:
            await asyncio.sleep(0.5)
            if STOP().exists():
                server.should_exit = True
            rt = getattr(app.state, "rt", None)
            if n % 60 == 0 and rt and rt._wanted() and not rt.simulated:
                keep_awake()
            n += 1

    side = asyncio.create_task(housekeeping())
    try:
        await server.serve()
    except SystemExit:                      # uvicorn exits this way when the port is taken
        return EXIT_PORT
    finally:
        side.cancel()
    return code


def main() -> int:
    ap = argparse.ArgumentParser(prog="nqa", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="run the app in this window")
    s = sub.add_parser("supervise", help="run the app and restart it if it fails")
    s.add_argument("--scheduled", action="store_true",
                   help="started by Task Scheduler: respect a manual stop today")
    sub.add_parser("open", help="start the app if needed and open the dashboard")
    sub.add_parser("stop", help="stop the app")
    sub.add_parser("status", help="show whether the app is running")
    from .backtest import cli as bt
    bt.add_parsers(sub)
    a = ap.parse_args()
    if a.cmd == "run":
        setup_logging("app")
        return asyncio.run(serve())
    if a.cmd in ("supervise", "open", "stop", "status"):
        from . import supervisor
        if a.cmd == "supervise":
            return supervisor.supervise(a.scheduled)
        return getattr(supervisor, a.cmd)()
    return bt.main(a)


if __name__ == "__main__":
    sys.exit(main())
