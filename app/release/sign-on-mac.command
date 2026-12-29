#!/bin/bash
# Signs the update.json of a release with the owner's secret key, on the owner's Mac, with what macOS has.
# A double-click asks for both files. The secret key is only read; a copy for the moment is deleted at the end.
want=65c42f5ceebc922f2a99ef1a380b51cca6ca74680082575ab88499e130db9855
stop() { echo; echo "NOT SIGNED: $1"; exit 1; }
pick() { /usr/bin/osascript -e 'on run given' -e 'POSIX path of (choose file with prompt (item 1 of given))' -e 'end run' "$1"; }
key=${1:-$(pick "1 of 2: your SECRET signing key")}
[ -f "$key" ] || stop "no key was chosen."
text=${2:-$(pick "2 of 2: update.json from the draft release")}
[ -f "$text" ] || stop "no update.json was chosen."
/usr/bin/grep -q '"id": "LudaPersistenceHarness"' "$text" || stop "that file is not the update.json of your installer."
work=$(/usr/bin/mktemp -d) || stop "no room for a moment's copy."
trap '/bin/rm -rf "$work"' EXIT
/bin/cp "$key" "$work/key" && /bin/chmod 600 "$work/key" || stop "the key could not be read."
if /usr/bin/grep -q "BEGIN OPENSSH PRIVATE KEY" "$work/key"; then
  /usr/bin/ssh-keygen -q -p -m PKCS8 -N "" -f "$work/key" >/dev/null || stop "the key could not be opened."
fi
known=$(/usr/bin/openssl rsa -in "$work/key" -noout -modulus | /usr/bin/shasum -a 256 | /usr/bin/cut -c1-64)
[ "$known" = "$want" ] || stop "this is not the secret half of the key your installer knows."
sig="$(/usr/bin/dirname "$text")/update.json.sig"
/usr/bin/openssl dgst -sha256 -sign "$work/key" -out "$work/raw" "$text" || stop "openssl could not sign."
/usr/bin/openssl rsa -in "$work/key" -pubout -out "$work/public" 2>/dev/null
/usr/bin/openssl dgst -sha256 -verify "$work/public" -signature "$work/raw" "$text" >/dev/null || stop "the signature does not fit."
/usr/bin/openssl base64 -A -in "$work/raw" -out "$sig" || stop "the signature could not be saved."
echo; /usr/bin/grep -E '"(version|file)"' "$text"
echo "SIGNED. Add this file to the draft release: $sig"
[ -n "$2" ] || /usr/bin/open -R "$sig"
