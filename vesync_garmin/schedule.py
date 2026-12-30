"""Run the sync daily with launchd, and show a notification when it fails."""

import os
import plistlib
import subprocess
import sys
from pathlib import Path

LABEL = "com.vesync-garmin.sync"
PLIST = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"


def plist(hour: int, minute: int, log_file: Path) -> dict:
    return {
        "Label": LABEL,
        "ProgramArguments": [
            sys.executable, "-m", "vesync_garmin", "sync", "--scheduled",
        ],
        # launchd runs a job missed during sleep on wake, but not one missed
        # while the Mac was off. RunAtLoad covers that by also running at login.
        "StartCalendarInterval": {"Hour": hour, "Minute": minute},
        "RunAtLoad": True,
        "StandardOutPath": str(log_file),
        "StandardErrorPath": str(log_file),
    }


def install(hour: int, minute: int, log_file: Path) -> None:
    uninstall()
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    PLIST.write_bytes(plistlib.dumps(plist(hour, minute, log_file)))
    subprocess.run(
        ["launchctl", "bootstrap", f"gui/{os.getuid()}", str(PLIST)], check=True
    )


def uninstall() -> bool:
    """Stop the daily sync. Returns whether there was one."""
    if not PLIST.exists():
        return False
    subprocess.run(
        ["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"],
        check=False, capture_output=True,
    )
    PLIST.unlink()
    return True


def notify(message: str) -> None:
    if sys.platform != "darwin":
        return
    script = (
        "on run argv\n"
        'display notification (item 1 of argv) with title "VeSync → Garmin"\n'
        "end run"
    )
    subprocess.run(
        ["osascript", "-e", script, message], check=False, capture_output=True
    )
