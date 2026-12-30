# VeSync to Garmin Connect sync

[![Tests](https://github.com/the-adi-g/vesync-garmin-sync/actions/workflows/test.yml/badge.svg)](https://github.com/the-adi-g/vesync-garmin-sync/actions/workflows/test.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Automatically sync weight and body composition from a VeSync / Etekcity smart scale to Garmin Connect, every day.**

I can't believe Garmin doesn't allow this. Garmin Connect won't import weight from VeSync
or Apple Health, so I built this. It's free and open source, and copies your weigh-ins
across from your Mac, Windows PC or Linux machine. No phone, paid app or third-party server is
involved.

**Please suggest changes to improve it!**
[Open an issue](https://github.com/the-adi-g/vesync-garmin-sync/issues/new) with an idea,
a problem, or a scale you'd like supported.

## Easy install (Mac and Windows)

No coding needed. Have your VeSync and Garmin passwords ready.

1. **[Download the ZIP](https://github.com/the-adi-g/vesync-garmin-sync/archive/refs/heads/main.zip)**
   and unzip it. On a Mac, double-click it. On Windows, right-click it and choose
   **Extract All**.
2. Open the new folder and double-click **`Install.command`** on a Mac, or **`Install.bat`**
   on Windows.
3. Your computer may block it the first time, because it came from the internet.
   - **Mac:** click **Done**, open **System Settings → Privacy & Security**, scroll down
     and click **Open Anyway**.
   - **Windows:** click **More info**, then **Run anyway**.
4. A window opens. Type your VeSync login, then your Garmin login. Nothing shows while you
   type a password, which is normal.
5. It lists the weigh-ins it found. Press **Enter** to send them.

That's it. It now runs every day at 9:00, or soon after your computer is next on, and you
can delete the download.

**To turn it off, update it or log in again**, download it and open the same file again.

## Manual install (Mac, Windows or Linux)

You need [uv](https://docs.astral.sh/uv/getting-started/installation/), which installs
Python for you. In a terminal:

```sh
git clone https://github.com/the-adi-g/vesync-garmin-sync.git
cd vesync-garmin-sync
uv sync
uv run vesync-garmin login            # VeSync, then Garmin (2FA works)
uv run vesync-garmin sync --dry-run   # shows what it would upload
uv run vesync-garmin sync             # uploads it
uv run vesync-garmin install          # Mac and Windows: repeats every day at 09:00
```

Use `install --at 07:30` for another time, and `uninstall` to stop.

**On Linux**, use cron instead of `install`. Run `crontab -e` and add this line with your
own path:

```
0 9 * * * /path/to/vesync-garmin-sync/.venv/bin/vesync-garmin sync
```

## Supported scales

| Scale | Status |
| --- | --- |
| Etekcity ESF-551 | Works. VeSync only returns recent weigh-ins, so older history can't be copied. |
| Other VeSync / Etekcity body scales | Should work if VeSync's cloud has the data. Untested. |

Tried another one? [Open an issue](https://github.com/the-adi-g/vesync-garmin-sync/issues)
with the model and whether it worked.

## What gets synced

- Weight
- Body fat, muscle mass, bone mass, body water, visceral fat, BMR and BMI, when the scale
  got an impedance reading (bare feet, until it finishes measuring)

VeSync's cloud has only weight and impedance, so the rest is calculated with formulas
[reverse-engineered from the app](https://github.com/ronnnnnnnnnnnnn/etekcity_esf551_ble).
Compare a dry run with your app. If they differ, edit `config.json` in the data folder:

- `"athlete": true` if your VeSync profile uses athlete mode
- `"weight_only": true` to send just the weight

## Passwords and privacy

Your logins go only to VeSync and Garmin. The VeSync password is kept in your system
keychain (Credential Manager on Windows), and the Garmin password isn't saved. Tokens and settings stay outside this
folder, readable only by you:

- Mac: `~/Library/Application Support/vesync-garmin/`
- Windows: `%LOCALAPPDATA%\vesync-garmin\`
- Linux: `~/.local/share/vesync-garmin/`

**Prefer environment variables, or have no keychain?**

```sh
cp .env.example .env && chmod 600 .env   # Windows: copy .env.example .env
```

Fill it in and run `login` as usual. Git ignores `.env`. See [SECURITY.md](SECURITY.md)
for details.

## FAQ

**Can Garmin Connect import weight from Apple Health?**
Garmin Connect sends data to Apple Health but doesn't read weight back, so a scale that
syncs with Apple Health still doesn't reach Garmin.

**Will it create duplicate weigh-ins?**
No. It skips anything Garmin already has within two minutes. A weigh-in you delete from
Garmin stays deleted.

**Several people use my scale. Whose weight is sent?**
Only yours. `login` asks which person you are.

**Can I upload older weigh-ins?**
`sync --all` uploads everything VeSync returns, which depends on the scale.

**It stopped working.**
On a Mac or Windows you get a notification saying why. Downloading it again and opening the
installer updates it and logs you in again, which fixes most problems. With the
manual install, run `git pull` and `uv run vesync-garmin login`. To see what VeSync
answers, run `uv run vesync-garmin -v sync --dry-run`.

## Disclaimer

Neither company offers a public API for this, so it uses the same private ones as their
apps, and a change on their side can break it. Not affiliated with or endorsed by Garmin,
VeSync or Etekcity. Not medical advice.

[MIT licensed](LICENSE).
