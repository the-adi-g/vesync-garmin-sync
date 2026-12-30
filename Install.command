#!/bin/bash
# Double-click this file to set up the sync on a Mac. Open it again to update,
# log in again, or turn the daily sync off.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
data="$HOME/Library/Application Support/vesync-garmin"

if [ -d "$here/.git" ]; then
  app="$here" # a developer's checkout: run it where it is
else
  # Background jobs can't read Downloads, and people empty it, so keep a copy.
  app="$data/app"
  (umask 077 && mkdir -p "$app")
  rm -rf "$app/vesync_garmin"
  cd "$here"
  cp -R vesync_garmin pyproject.toml uv.lock README.md LICENSE THIRD_PARTY_NOTICES.md "$app/"
fi

uv="$(command -v uv || true)"
for place in "$data/uv/uv" "$HOME/.local/bin/uv" /opt/homebrew/bin/uv /usr/local/bin/uv; do
  if [ -z "$uv" ] && [ -x "$place" ]; then uv="$place"; fi
done
if [ -z "$uv" ]; then
  echo "Downloading uv, which installs Python and everything else this needs..."
  curl -LsSf https://astral.sh/uv/install.sh | UV_UNMANAGED_INSTALL="$data/uv" sh
  uv="$data/uv/uv"
fi

echo "Getting things ready. The first time takes about a minute..."
"$uv" sync --quiet --locked --no-dev --python 3.14 --project "$app"
echo
exec "$app/.venv/bin/python" -m vesync_garmin setup
