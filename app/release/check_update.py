"""Prove what installed programs find when they look for a new version, as they prove it themselves
(app/windows/Update.cs). Needs no private key, changes nothing and uploads nothing.

    python -B app/release/check_update.py <folder with the installer, update.json, update.json.sig>
                                                  before publishing: the three files of the release
    python -B app/release/check_update.py --page  after it: what the page of the project gives now
    [--product <product.json>]

update.json names one installer. It has to lie beside it under the name it has on the page, with
the size and the SHA-256 named there, and the text must be signed with one of the "update_keys" of
product.json. The last line says how long the text counts: sign and upload it again before that.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import json
import re
import sys
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
LATEST = "/releases/latest/download/"
SHA256_INFO = bytes.fromhex("3031300d060960864801650304020105000420")
BYTES = 384
MOST = 2 << 30


class NotGood(Exception):
    """What an installed program would refuse."""


def signed(text: bytes, signature: bytes, keys: list[str]) -> bool:
    """RSA, PKCS #1 v1.5, SHA-256, exponent 65537: what sign.ps1 makes."""
    end = SHA256_INFO + hashlib.sha256(text).digest()
    whole = b"\x00\x01" + b"\xff" * (BYTES - len(end) - 3) + b"\x00" + end
    number = int.from_bytes(signature)
    for key in keys:
        modulus = int.from_bytes(base64.b64decode(key))
        fits = len(signature) == BYTES and number < modulus
        if fits and pow(number, 65537, modulus) == int.from_bytes(whole):
            return True
    return False


def prove(product: dict, text: bytes, signature: bytes, get: Callable[[str], bytes]) -> list[str]:
    """What is good, in lines. get(address) -> the installer."""
    address, keys = str(product.get("update_address", "")), product.get("update_keys") or []
    if LATEST not in address or not keys:
        raise NotGood("product.json has no update_address or no update_keys: no program looks")
    try:
        proof = base64.b64decode(signature.strip(), validate=True)
    except binascii.Error:
        proof = b""
    if not signed(text, proof, keys):
        raise NotGood("update.json is not signed with a key of product.json")
    said = json.loads(text)
    version, now = said["version"], datetime.now(UTC)
    if said["id"] != product["id"] or version != product["version"]:
        raise NotGood(f"it is {said['id']} {version}, product.json says {product['version']}")
    ends = datetime.fromisoformat(said["ends"])
    if ends <= now:
        raise NotGood(f"it counted until {said['ends']} only")
    begins = f"{address.partition(LATEST)[0]}/releases/download/v{version}/"
    name = said["address"].removeprefix(begins)
    if said["address"] != begins + name or not re.fullmatch(r"[A-Za-z0-9._-]+", name):
        raise NotGood(f"its installer is not in the release v{version}: {said['address']}")
    setup = get(said["address"])
    if (len(setup), hashlib.sha256(setup).hexdigest()) != (said["size"], said["sha256"]):
        raise NotGood(f"{name} is not the file that was signed")
    return [
        f"version {version}, for programs from {said['follows']} on",
        f"installer {name}, {len(setup)} bytes, SHA-256 {said['sha256']}",
        f"signed, and counts until {said['ends'][:10]} ({(ends - now).days} days)",
    ]


def load(address: str) -> bytes:
    """As a stranger: no sign-in. https only, but for this very PC in the checks."""
    request = urllib.request.Request(address, headers={"User-Agent": "updater"})
    with urllib.request.urlopen(request, timeout=60) as answer:
        if not answer.url.startswith(("https://", "http://127.0.0.1:")):
            raise NotGood(f"{address} leads to a place that is not secured")
        return answer.read(MOST)


def look(folder: Path | None, product: dict) -> list[str]:
    if folder is None:
        address = str(product.get("update_address", ""))
        if not address:
            raise NotGood("product.json has no update_address")
        return prove(product, load(address), load(f"{address}.sig"), load)

    def beside(address: str) -> bytes:
        return (folder / address.rpartition("/")[2]).read_bytes()

    text, signature = (folder / name for name in ("update.json", "update.json.sig"))
    return prove(product, text.read_bytes(), signature.read_bytes(), beside)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("folder", type=Path, nargs="?")
    where.add_argument("--page", action="store_true")
    parser.add_argument("--product", type=Path, default=HERE.parent / "product.json")
    args = parser.parse_args(argv)
    try:
        product = json.loads(args.product.read_text(encoding="utf-8"))
        good = look(None if args.page else args.folder, product)
    except (NotGood, OSError, ValueError, KeyError, TypeError) as fault:
        sys.stderr.write(f"NO PROGRAM WOULD TAKE IT: {type(fault).__name__}: {fault}\n")
        return 1
    sys.stdout.write("\n".join(["good", *good]) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
