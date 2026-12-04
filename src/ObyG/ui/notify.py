"""Tell the user a long job has finished when they are looking somewhere else."""

from __future__ import annotations

import os


def app_is_in_front(widget) -> bool:
    """True while one of this process's windows is the foreground window."""
    try:
        import ctypes

        user32 = ctypes.windll.user32
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), ctypes.byref(pid))
        return pid.value == os.getpid()
    except (AttributeError, OSError):  # not Windows
        return widget.focus_displayof() is not None


def play_done_sound(widget) -> None:
    try:
        import winsound

        winsound.PlaySound("SystemNotification", winsound.SND_ALIAS | winsound.SND_ASYNC)
    except (ImportError, RuntimeError):
        widget.bell()


def notify_if_away(widget) -> bool:
    """Play the notification sound unless the app is in front; return whether it was played."""
    if app_is_in_front(widget):
        return False
    play_done_sound(widget)
    return True
