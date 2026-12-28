#!/bin/bash
# Build only the native window. The local runtime is installed separately.
set -euo pipefail
cd "$(dirname "$0")/.."
target=${1:?Specify a new output path ending in .app}
[[ "$target" == /*.app && ! -e "$target" ]] || { echo "Choose an unused absolute .app path"; exit 1; }
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
bundle="$tmp/Persistence Harness.app"
mkdir -p "$bundle/Contents/"{MacOS,Resources} "$tmp/icon.iconset"
cp macos/Info.plist "$bundle/Contents/"
swiftc -target arm64-apple-macosx14.0 -parse-as-library -O macos/main.swift macos/Onboarding.swift macos/LocalUpdates.swift -o "$bundle/Contents/MacOS/Harness"
for n in 16 32 128 256 512; do
  sips -z "$n" "$n" ui/static/icon-512.png --out "$tmp/icon.iconset/icon_${n}x${n}.png" >/dev/null
  sips -z "$((n*2))" "$((n*2))" ui/static/icon-512.png --out "$tmp/icon.iconset/icon_${n}x${n}@2x.png" >/dev/null
done
iconutil -c icns "$tmp/icon.iconset" -o "$bundle/Contents/Resources/Harness.icns"
ditto --noextattr --norsrc "$bundle" "$target"
codesign --force --sign - "$target"
codesign --verify --strict "$target"
