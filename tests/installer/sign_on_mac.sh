#!/bin/bash
# On a Mac: sign-on-mac.command with a throwaway key in each form an app may have saved it in, and a wrong one.
# Leaves update.json, update.json.sig and the public half in the folder given, for the Windows machine to prove.
set -eu
out=$1 here=$(cd "$(dirname "$0")/../.." && pwd) work=$(mktemp -d)
mkdir -p "$out"; cd "$work"
ssh-keygen -q -t rsa -b 3072 -N "" -C throwaway -f openssh
cp openssh pkcs8; ssh-keygen -q -p -m PKCS8 -N "" -f pkcs8 >/dev/null
cp openssh pem; ssh-keygen -q -p -m PEM -N "" -f pem >/dev/null
/usr/bin/openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out other 2>/dev/null
head -1 openssh pkcs8 pem; /usr/bin/openssl version
/usr/bin/openssl rsa -in pkcs8 -noout -modulus > modulus.txt
known=$(shasum -a 256 < modulus.txt | cut -c1-64)
sed "s/^want=.*/want=$known/" "$here/app/release/sign-on-mac.command" > sign.command
printf 'made-up installer' > "Luda-Persistence-Harness-1.2.2-setup.exe"
python3 - "$here" <<'P'
import sys
sys.path.insert(0, f"{sys.argv[1]}/app/release")
import json, update_text
from datetime import UTC, datetime
from pathlib import Path
product = json.loads(Path(f"{sys.argv[1]}/app/release/fork-product.json").read_text())
name = f"Luda-Persistence-Harness-{product['version']}-setup.exe"
Path(name).write_bytes(b"made-up installer")
Path("update.json").write_text(update_text.text(product, Path(name), name, "Made up, with “signs”.", "1.0.0", 30, datetime.now(UTC)), encoding="utf-8")
P
for form in openssh pkcs8 pem; do
  rm -f update.json.sig; before=$(shasum "$form")
  bash sign.command "$work/$form" "$work/update.json"
  [ "$(shasum "$form")" = "$before" ] || { echo "the key file was changed"; exit 1; }
  cp update.json.sig "sig-$form"
done
cmp sig-openssh sig-pkcs8; cmp sig-openssh sig-pem
if bash sign.command "$work/other" "$work/update.json"; then echo "a wrong key was taken"; exit 1; fi
if bash "$here/app/release/sign-on-mac.command" "$work/openssh" "$work/update.json"; then echo "the real file took a throwaway key"; exit 1; fi

# The double-click: nothing is given, so the file asks. First its question as it is, which has to be real AppleScript.
grep '^pick()' "$here/app/release/sign-on-mac.command" | grep -o "'[^']*'" | tr -d "'" > ask.applescript
cat ask.applescript; [ "$(wc -l < ask.applescript)" -eq 3 ]
osacompile -o ask.scpt ask.applescript
# Then the whole way. Only the window that waits for a click is replaced, by the path it would give back.
window='choose file with prompt (item 1 of argv)' click='POSIX file (system attribute ("PICK" \& (character 1 of (item 1 of argv))))'
sed "s/$window/$click/" sign.command > clicked.command
if cmp -s sign.command clicked.command; then echo "the window was not found"; exit 1; fi
mkdir "a stick" "my downloads"; cp openssh "a stick/my key"; cp update.json "my downloads"
PICK1="$work/a stick/my key" PICK2="$work/my downloads/update.json" bash clicked.command
cmp update.json.sig "my downloads/update.json.sig"
# A key with a passphrase asks for it in the window of the Terminal.
cp openssh locked; ssh-keygen -q -p -N "a made-up phrase" -f locked >/dev/null; rm "my downloads/update.json.sig"
PICK1="$work/locked" PICK2="$work/my downloads/update.json" expect -c 'set timeout 30; spawn bash clicked.command
expect "passphrase" {} default { exit 1 }
sleep 1; send "a made-up phrase\r"
expect eof {} timeout { puts "it does not go on"; exec pkill -9 ssh-keygen; exit 1 }
exit [lindex [wait] 3]'
cmp update.json.sig "my downloads/update.json.sig"

cp update.json update.json.sig modulus.txt "$out"
echo "all forms sign alike, also by double-click, and wrong keys are refused"
