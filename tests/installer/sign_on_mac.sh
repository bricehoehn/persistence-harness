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
cp update.json update.json.sig modulus.txt "$out"
echo "all forms sign alike, wrong keys are refused"
