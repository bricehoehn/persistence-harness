"""Makes what a release needs beside the finished installer: the installer under the name it has on the page,
and update.json, the text by which installed copies find it. Needs no key.

    python -B app/release/update_text.py <installer> <new folder> [--product <product.json>]
        [--notes <text file>] [--follows 1.0.0] [--days 365]

The owner signs update.json afterwards on a Mac (docs/other-ai/RELEASE.md), which makes update.json.sig. The secret
key is on no machine that builds. check_update.py proves the three together. After --days the text no longer
counts, and installed copies are told that nothing is known about newer versions: until then a new release, or
the same one with a new text, is due.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
LATEST = "/releases/latest/download/update.json"
MOST_NOTES, MOST_DAYS = 2000, 730


def text(product: dict, setup: Path, name: str, notes: str, follows: str, days: int, now: datetime) -> str:
    version, address = product["version"], product.get("update_address", "")
    if not address.endswith(LATEST) or not product.get("update_keys"):
        raise ValueError("the product has no update_address of a release page, or no update_keys")
    if version not in setup.name:
        raise ValueError(f"{setup.name} is not version {version}")
    if not re.fullmatch(r"\d+\.\d+\.\d+", follows) or not 1 <= days <= MOST_DAYS or len(notes) > MOST_NOTES:
        raise ValueError(f"--follows like 1.0.0, --days 1 to {MOST_DAYS}, notes of {MOST_NOTES} letters at most")

    def told(when: datetime) -> str:
        return when.strftime("%Y-%m-%dT%H:%M:%SZ")

    whole = setup.read_bytes()
    return json.dumps(
        {
            "id": product["id"],
            "version": version,
            "built": told(now),
            "ends": told(now + timedelta(days=days)),
            "follows": follows,
            "address": f"{address.removesuffix(LATEST)}/releases/download/v{version}/{name}",
            "file": name,
            "size": len(whole),
            "sha256": hashlib.sha256(whole).hexdigest(),
            "notes": notes,
        },
        indent=2,
    )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("setup", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--product", type=Path, default=HERE / "fork-product.json")
    parser.add_argument("--notes", type=Path)
    parser.add_argument("--follows", default="1.0.0")
    parser.add_argument("--days", type=int, default=365)
    args = parser.parse_args(argv)
    product = json.loads(args.product.read_text(encoding="utf-8"))
    notes = args.notes.read_text(encoding="utf-8").strip() if args.notes else ""
    # The page allows no blanks in a name. The installer knows itself with "-" in their place too.
    name = args.setup.name.replace(" ", "-")
    try:
        made = text(product, args.setup, name, notes, args.follows, args.days, datetime.now(UTC))
    except ValueError as fault:
        sys.stderr.write(f"NO UPDATE TEXT: {fault}\n")
        return 1
    args.out.mkdir(parents=True)
    shutil.copyfile(args.setup, args.out / name)
    (args.out / "update.json").write_bytes(made.encode())
    sys.stdout.write(f"{args.out / name}\n{made}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
