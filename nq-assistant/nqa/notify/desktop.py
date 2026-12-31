"""Windows toast notifications through the WinRT API (no PowerShell process per alert)."""
from __future__ import annotations

import sys

APP_ID = "NQAssistant.TradingAlerts"
_toaster = None


def register() -> None:
    """Give the app a name in Windows' notification settings (current user only)."""
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{APP_ID}") as k:
        winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, "NQ Assistant")


def show(title: str, body: str, url: str | None = None, urgent: bool = False) -> None:
    if sys.platform != "win32":
        raise RuntimeError("desktop notifications need Windows")
    from windows_toasts import InteractableWindowsToaster, Toast, ToastDuration
    global _toaster
    if _toaster is None:
        register()
        _toaster = InteractableWindowsToaster("NQ Assistant", APP_ID)
    # A toast shows about four lines, so the most important ones are joined on two.
    lines = [x for x in body.split("\n") if x]
    half = (len(lines) + 1) // 2
    t = Toast([title, "  ·  ".join(lines[:half]), "  ·  ".join(lines[half:])])
    t.duration = ToastDuration.Long if urgent else ToastDuration.Short
    if url:
        t.launch_action = url
    t.audio = None
    from windows_toasts import ToastAudio
    t.audio = ToastAudio(silent=True)       # the app plays its own distinct sounds
    _toaster.show_toast(t)
