"""Run the sync daily, and show a notification when it fails.

Uses launchd on a Mac and Task Scheduler on Windows.
"""

import os
import plistlib
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

MAC = sys.platform == "darwin"
WINDOWS = sys.platform == "win32"
SUPPORTED = MAC or WINDOWS

LABEL = "com.vesync-garmin.sync"
PLIST = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
TASK = "VeSync to Garmin sync"
ARGUMENTS = ["-m", "vesync_garmin", "sync", "--scheduled"]


def installed() -> bool:
    if WINDOWS:
        return _quiet("schtasks", "/query", "/tn", TASK).returncode == 0
    return PLIST.exists()


def install(hour: int, minute: int, log_file: Path) -> None:
    uninstall()
    if WINDOWS:
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder, "task.xml")
            file.write_text(task_xml(hour, minute), encoding="utf-16")
            subprocess.run(
                ["schtasks", "/create", "/tn", TASK, "/xml", str(file)],
                check=True, stdout=subprocess.DEVNULL,
            )
        return
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    PLIST.write_bytes(plistlib.dumps(plist(hour, minute, log_file)))
    subprocess.run(
        ["launchctl", "bootstrap", f"gui/{os.getuid()}", str(PLIST)], check=True
    )


def uninstall() -> bool:
    """Stop the daily sync. Returns whether there was one."""
    if not installed():
        return False
    if WINDOWS:
        subprocess.run(
            ["schtasks", "/delete", "/f", "/tn", TASK],
            check=True, stdout=subprocess.DEVNULL,
        )
        return True
    _quiet("launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}")
    PLIST.unlink()
    return True


def plist(hour: int, minute: int, log_file: Path) -> dict:
    return {
        "Label": LABEL,
        "ProgramArguments": [sys.executable, *ARGUMENTS],
        # launchd runs a job missed during sleep on wake, but not one missed
        # while the Mac was off. RunAtLoad covers that by also running at login.
        "StartCalendarInterval": {"Hour": hour, "Minute": minute},
        "RunAtLoad": True,
        "StandardOutPath": str(log_file),
        "StandardErrorPath": str(log_file),
    }


def task_xml(hour: int, minute: int) -> str:
    # pythonw runs without opening a window. StartWhenAvailable catches up on a
    # run missed while the PC was off or asleep.
    program = Path(sys.executable).with_name("pythonw.exe")
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>2026-01-01T{hour:02}:{minute:02}:00</StartBoundary>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Settings>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT1H</ExecutionTimeLimit>
  </Settings>
  <Actions>
    <Exec>
      <Command>{escape(str(program))}</Command>
      <Arguments>{" ".join(ARGUMENTS)}</Arguments>
    </Exec>
  </Actions>
</Task>
"""


def notify(message: str) -> None:
    if MAC:
        script = (
            "on run argv\n"
            'display notification (item 1 of argv) with title "VeSync → Garmin"\n'
            "end run"
        )
        _quiet("osascript", "-e", script, message)
    elif WINDOWS:
        # The message goes in a variable, so it can't be run as code.
        script = (
            "Add-Type -AssemblyName System.Windows.Forms, System.Drawing;"
            "$n = New-Object System.Windows.Forms.NotifyIcon;"
            "$n.Icon = [System.Drawing.SystemIcons]::Warning;"
            "$n.Visible = $true;"
            "$n.ShowBalloonTip(10000, 'VeSync to Garmin', $env:SYNC_MESSAGE, 'Warning');"
            "Start-Sleep 12; $n.Dispose()"
        )
        _quiet(
            "powershell", "-NoProfile", "-Command", script,
            env=os.environ | {"SYNC_MESSAGE": message[:250]},
        )


def _quiet(*command: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        command, check=False, capture_output=True, env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
