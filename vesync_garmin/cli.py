"""Command line."""

import argparse
import asyncio
import json
import logging
import os
import subprocess
import sys
import time
from datetime import datetime
from getpass import getpass
from pathlib import Path

import keyring
import keyring.errors
from dotenv import load_dotenv
from garminconnect import (
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectConsentRequiredError,
    GarminConnectTooManyRequestsError,
)
from pyvesync import VeSync
from pyvesync.const import TwoFactorAuthMethod
from pyvesync.utils.errors import (
    VeSyncError,
    VeSyncLoginError,
    VeSyncServerError,
    VeSyncTwoFactorRequiredError,
)
from tzlocal import get_localzone_name

from . import schedule, vesync
from .garmin import GarminAccount, UploadError
from .readings import Composition, Reading, composition
from .sync import Delivered, MemberError, Result, select, sync

# Outside the repo, so logins are never committed or synced along with it.
if schedule.WINDOWS:
    DATA = Path(os.environ["LOCALAPPDATA"], "vesync-garmin")
elif schedule.MAC:
    DATA = Path.home() / "Library/Application Support/vesync-garmin"
else:
    DATA = Path.home() / ".local/share/vesync-garmin"
INSTALLER = "Install.bat" if schedule.WINDOWS else "Install.command"
ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
CONFIG = DATA / "config.json"
VESYNC_TOKEN = DATA / "vesync_token.json"
GARMIN_TOKENS = DATA / "garmin"
DELIVERED = DATA / "delivered.json"
LOG = DATA / "sync.log"
KEYCHAIN = "vesync-garmin"

NETWORK_ERRORS = (VeSyncServerError, GarminConnectConnectionError)
EXPECTED_ERRORS = (
    VeSyncError,
    vesync.ScaleError,
    MemberError,
    UploadError,
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectTooManyRequestsError,
)


def load_config() -> dict:
    return json.loads(CONFIG.read_text()) if CONFIG.exists() else {}


def save_config(config: dict) -> None:
    CONFIG.write_text(json.dumps(config, indent=2) + "\n")


def load_env(path: Path = ENV_FILE) -> None:
    """Read the optional .env file. Variables that are already set win."""
    if not path.exists():
        return
    # Windows has no such mode bits; there, your user folder is already private.
    if not schedule.WINDOWS and path.stat().st_mode & 0o077:
        sys.exit(f"Other users can read your passwords. Run: chmod 600 {path}")
    load_dotenv(path, interpolate=False)  # so a $ in a password stays a $


def fetch(config: dict) -> list[Reading]:
    email = config.get("vesync_email")
    if not email:
        raise VeSyncLoginError("Not logged in to VeSync")
    password = os.getenv("VESYNC_PASSWORD") or saved_password(email)
    if not password:
        raise VeSyncLoginError("No saved VeSync password")

    async def run() -> list[Reading]:
        async with vesync.session(email, password, VESYNC_TOKEN, get_localzone_name()) as api:
            return await vesync.fetch(api)

    return asyncio.run(run())


def saved_password(email: str) -> str | None:
    try:
        return keyring.get_password(KEYCHAIN, email)
    except keyring.errors.KeyringError:
        return None


def save_password(email: str, password: str) -> None:
    try:
        keyring.set_password(KEYCHAIN, email, password)
    except keyring.errors.KeyringError:
        print("  No keychain here. Set VESYNC_PASSWORD in .env for later syncs.")


# --- login -------------------------------------------------------------------


def cmd_login(args: argparse.Namespace) -> None:
    config = load_config()
    if args.only != "garmin":
        login_vesync(config)
    if args.only != "vesync":
        login_garmin()
    print("\nNext: uv run vesync-garmin sync --dry-run")


def cmd_setup(_: argparse.Namespace) -> None:
    """Everything in one go, for people who opened the installer."""
    if not schedule.SUPPORTED:
        sys.exit("setup needs a Mac or Windows. The README has the steps for Linux.")
    if schedule.installed():
        print("The daily sync is already on.")
        if input("Press Return to set it up again, or type off to stop it: ").strip():
            schedule.uninstall()
            print("Daily sync turned off.")
            return
    print("Nothing shows while you type a password. That's normal.\n")
    login_vesync(load_config())
    login_garmin()
    print()
    cmd_sync(parser().parse_args(["sync", "--dry-run"]))
    question = "\nSend new weigh-ins to Garmin now, and every day at 09:00? [Y/n] "
    if input(question).strip().lower() not in ("", "y", "yes"):
        sys.exit(f"Nothing was sent. Open {INSTALLER} again if you change your mind.")
    cmd_sync(parser().parse_args(["sync"]))
    cmd_install(parser().parse_args(["install"]))
    print("\nAll done. You can close this window.")


def login_vesync(config: dict) -> None:
    print("VeSync")
    email = os.getenv("VESYNC_EMAIL") or input("  Email: ").strip()
    password = os.getenv("VESYNC_PASSWORD") or getpass("  Password: ")

    async def run() -> list[Reading]:
        async with VeSync(email, password, time_zone=get_localzone_name()) as api:
            try:
                await api.login()
            except VeSyncTwoFactorRequiredError as challenge:
                await second_factor(api, challenge)
            await api.save_credentials(VESYNC_TOKEN)
            # Saved before the fetch, so a scale problem doesn't undo the login.
            if not os.getenv("VESYNC_PASSWORD"):
                save_password(email, password)
            config.update(vesync_email=email, member=None)
            save_config(config)
            print("  Logged in. Looking for weigh-ins...")
            return await vesync.fetch(api)

    readings = asyncio.run(run())
    print(f"  Found {len(readings)} weigh-ins.")
    config["member"] = choose_member(readings)
    save_config(config)


async def second_factor(api: VeSync, challenge: VeSyncTwoFactorRequiredError) -> None:
    method = challenge.methods[0]
    if method == TwoFactorAuthMethod.EMAIL:
        await api.send_2fa_email_code()
        prompt = "  Code VeSync emailed you: "
    elif method == TwoFactorAuthMethod.OTP:
        prompt = "  Code from your authenticator app: "
    else:
        prompt = "  Backup code: "
    await api.complete_2fa_login(input(prompt).strip(), method)
    # Otherwise the daily sync gets stuck on a code when the token expires.
    await api.set_device_trust(True)


def choose_member(readings: list[Reading]) -> str | None:
    """Whose weigh-ins to send, if more than one person uses the scale."""
    latest = {r.member: r for r in readings}  # oldest first, so the last one wins
    if len(latest) < 2:
        return next(iter(latest), None)
    print("  Several people use this scale. Which one is you?")
    members = list(latest)
    for number, member in enumerate(members, 1):
        print(f"    {number}. last weigh-in {describe(latest[member])}")
    while True:
        answer = input("  Number: ").strip()
        if answer.isdigit() and 1 <= int(answer) <= len(members):
            return members[int(answer) - 1]


def login_garmin() -> None:
    print("Garmin Connect")
    email = os.getenv("GARMIN_EMAIL") or input("  Email: ").strip()
    password = os.getenv("GARMIN_PASSWORD") or getpass(
        "  Password (used once, not saved): "
    )
    GarminAccount.log_in(
        email, password, GARMIN_TOKENS, lambda: input("  Code Garmin sent you: ").strip()
    )
    print("  Logged in.")


# --- sync --------------------------------------------------------------------


def cmd_sync(args: argparse.Namespace) -> None:
    config = load_config()
    if args.all:
        since = 0.0
    elif args.since:
        since = args.since.timestamp()
    else:
        since = time.time() - args.days * 86400

    def body_of(reading: Reading) -> Composition | None:
        if config.get("weight_only"):
            return None
        return composition(reading, athlete=bool(config.get("athlete")))

    readings = select(fetch(config), config.get("member"), since)
    result = sync(
        readings,
        GarminAccount.resume(GARMIN_TOKENS),
        Delivered(DELIVERED),
        body_of,
        dry_run=args.dry_run,
    )
    report(result, len(readings), body_of)


def report(result: Result, total: int, body_of) -> None:
    groups = (
        ("Uploaded", result.uploaded),
        ("Not shown yet", result.unconfirmed),
        ("Would upload", result.would_upload),
    )
    for label, readings in groups:
        for r in readings:
            print(f"{label:<14}{describe(r, body_of(r))}")
    new = sum(len(readings) for _, readings in groups)
    print(f"{total} weigh-ins from VeSync in this period, {new} new to Garmin.")
    if result.unconfirmed:
        print("Garmin hasn't listed some of them yet. The next sync checks again.")


def describe(r: Reading, body: Composition | None = None) -> str:
    text = f"{r.taken_at:%Y-%m-%d %H:%M}  {r.weight_kg:.2f} kg ({r.weight_kg / 0.45359237:.1f} lb)"
    if body:
        text += f"  fat {body.body_fat_pct}%  muscle {body.muscle_kg} kg  water {body.water_pct}%"
    return text


def run_scheduled(args: argparse.Namespace) -> None:
    """Sync unattended: wait out a missing network, and notify on failure."""
    print(f"--- {datetime.now():%Y-%m-%d %H:%M}", flush=True)
    for remaining in (2, 1, 0):
        try:
            return cmd_sync(args)
        except Exception as e:
            retry = isinstance(e, NETWORK_ERRORS) and not isinstance(
                e, GarminConnectConsentRequiredError
            )
            if retry and remaining:
                print(f"{e}. Trying again in a minute.", flush=True)
                time.sleep(60)
                continue
            schedule.notify(explain(e))
            raise


def explain(e: Exception) -> str:
    if isinstance(e, GarminConnectAuthenticationError):
        return f"Garmin: {e}. Open {INSTALLER} to log in again."
    if isinstance(e, VeSyncLoginError):
        return f"VeSync: {e}. Open {INSTALLER} to log in again."
    if isinstance(e, GarminConnectConsentRequiredError):
        return (
            "Garmin needs your consent for uploads. In Garmin Connect, turn on "
            "device upload under your privacy settings, then sync again."
        )
    if isinstance(e, GarminConnectTooManyRequestsError):
        return f"Garmin is rate-limiting. Wait an hour before retrying. ({e})"
    return str(e) or type(e).__name__


# --- schedule ----------------------------------------------------------------


def cmd_install(args: argparse.Namespace) -> None:
    if not schedule.SUPPORTED:
        sys.exit("install needs a Mac or Windows. On Linux, use cron; the README shows how.")
    schedule.install(args.at.hour, args.at.minute, LOG)
    print(f"Syncing daily at {args.at:%H:%M}. Log: {LOG}")


def cmd_uninstall(_: argparse.Namespace) -> None:
    print("Daily sync removed." if schedule.uninstall() else "It wasn't installed.")


# --- entry point ---------------------------------------------------------------


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="vesync-garmin", description="Copy VeSync scale weigh-ins to Garmin Connect.")
    p.add_argument("-v", "--verbose", action="store_true", help="show each request")
    sub = p.add_subparsers(required=True)

    setup = sub.add_parser("setup", help="log in, sync and repeat daily")
    setup.set_defaults(run=cmd_setup)

    login = sub.add_parser("login", help="log in to VeSync and Garmin")
    login.add_argument("--only", choices=("vesync", "garmin"))
    login.set_defaults(run=cmd_login)

    s = sub.add_parser("sync", help="send new weigh-ins to Garmin")
    period = s.add_mutually_exclusive_group()
    period.add_argument("--days", type=int, default=30, help="default: 30")
    period.add_argument("--since", type=datetime.fromisoformat, metavar="YYYY-MM-DD")
    period.add_argument("--all", action="store_true", help="your whole history")
    s.add_argument("--dry-run", action="store_true", help="show, don't upload")
    s.add_argument("--scheduled", action="store_true", help=argparse.SUPPRESS)
    s.set_defaults(run=cmd_sync)

    i = sub.add_parser("install", help="sync every day")
    i.add_argument(
        "--at", metavar="HH:MM", default="09:00",
        type=lambda v: datetime.strptime(v, "%H:%M"),
    )
    i.set_defaults(run=cmd_install)
    sub.add_parser("uninstall", help="stop syncing daily").set_defaults(run=cmd_uninstall)
    return p


def main() -> None:
    args = parser().parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    if args.verbose:
        logging.getLogger("vesync_garmin").setLevel(logging.DEBUG)
    os.umask(0o077)
    load_env()
    DATA.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None:  # Windows runs the daily sync without a console
        sys.stdout = sys.stderr = LOG.open("a", encoding="utf-8", buffering=1)
    try:
        if getattr(args, "scheduled", False):
            run_scheduled(args)
        else:
            args.run(args)
    except EXPECTED_ERRORS as e:
        sys.exit(explain(e))
    except subprocess.CalledProcessError as e:
        sys.exit(f"Couldn't schedule the daily sync: {e}")
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nCancelled.")
