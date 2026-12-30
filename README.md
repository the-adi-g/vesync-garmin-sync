# VeSync to Garmin Connect sync

[![Tests](https://github.com/the-adi-g/vesync-garmin-sync/actions/workflows/test.yml/badge.svg)](https://github.com/the-adi-g/vesync-garmin-sync/actions/workflows/test.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Automatically sync weight and body composition from a VeSync / Etekcity smart scale to Garmin Connect, every day.**

Garmin Connect doesn't import weight from VeSync or Apple Health. This free, open source
tool copies your weigh-ins across from your Mac or a Linux machine. No phone, paid app or
third-party server is involved.

## Setup

You need [uv](https://docs.astral.sh/uv/getting-started/installation/), which installs
Python for you. In a terminal:

```sh
git clone https://github.com/the-adi-g/vesync-garmin-sync.git
cd vesync-garmin-sync
uv run vesync-garmin login            # VeSync, then Garmin (2FA works)
uv run vesync-garmin sync --dry-run   # shows what it would upload
uv run vesync-garmin sync             # uploads it
uv run vesync-garmin install          # Mac: repeats every day at 09:00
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
keychain, and the Garmin password isn't saved. Tokens and settings stay outside this
folder, readable only by you:

- Mac: `~/Library/Application Support/vesync-garmin/`
- Linux: `~/.local/share/vesync-garmin/`

**Prefer environment variables, or have no keychain?**

```sh
cp .env.example .env && chmod 600 .env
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
On a Mac you get a notification saying why. If a login expired, run
`uv run vesync-garmin login` again. Otherwise update with `git pull`, then see what VeSync
answers with `uv run vesync-garmin -v sync --dry-run`.

## Disclaimer

Neither company offers a public API for this, so it uses the same private ones as their
apps, and a change on their side can break it. Not affiliated with or endorsed by Garmin,
VeSync or Etekcity. Not medical advice.

[MIT licensed](LICENSE).
