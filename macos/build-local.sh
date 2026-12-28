#!/bin/bash
# Build the local app on Apple Silicon. No service starts and no settings change.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
if [[ $(uname -s) != Darwin || $(uname -m) != arm64 || $(sw_vers -productVersion | cut -d. -f1) -lt 14 ]]; then
  echo 'Use macOS 14 or later on Apple Silicon.' >&2
  exit 1
fi
xcode-select -p >/dev/null || { echo 'Install the Apple Command Line Tools first.' >&2; exit 1; }
[[ -e .git ]] && [[ -z $(git status --porcelain) ]] || {
  echo 'Use a clean Git checkout. See MACOS.md.' >&2
  exit 1
}
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
cache="$temp/downloads"
if [[ $# -ge 1 ]]; then
  out=$1
else
  out="$(mktemp -d "$HOME/Downloads/Persistence-Harness.XXXXXX")/Mac"
fi
if [[ $# -ge 2 ]]; then cache=$2; fi
mkdir -p "$cache"
# The Apple command line tools supply python3. Use it only to read the lock file.
lock() {
  /usr/bin/python3 -IB -c 'import json,sys
with open("macos/dependencies.json") as f: print(json.load(f)["python.tar.gz"][sys.argv[1]])' "$1"
}
archive="$cache/python.tar.gz"
if [[ ! -e "$archive" ]]; then
  /usr/bin/curl -q -fLsS --proto '=https' --proto-redir '=https' --retry 2 \
    --connect-timeout 20 --max-time 600 -o "$temp/python.tar.gz" "$(lock url)"
  mv "$temp/python.tar.gz" "$archive"
fi
[[ -f "$archive" && ! -L "$archive" && $(shasum -a 256 "$archive" | cut -d' ' -f1) == "$(lock sha256)" ]] || {
  echo 'Python download did not match the pinned checksum.' >&2
  exit 1
}
tar -xzf "$archive" -C "$temp"
"$temp/python/bin/python3.13" -IB -c 'import sys
sys.path.insert(0, ".")
from macos.release import main
main()' --local-install --cache "$cache" --out "$out"
if [[ $# == 0 ]]; then open "$out"; fi
