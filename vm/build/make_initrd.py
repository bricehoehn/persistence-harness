"""The installer's initrd with our answers and setup files added.

The Linux kernel accepts several compressed cpio archives one after another,
so the original initrd from the DVD is kept as it is and a small archive is
appended holding /preseed.cfg (read by debian-installer automatically) and
/vmfiles/ (copied into the new system by the preseed's late_command).

The result holds the guest's private host key: install.py writes it in a folder
only the user can read and removes it when the build ends.
"""

from __future__ import annotations

import gzip
import secrets
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent


def newc(entries: list[tuple[str, int, bytes]]) -> bytes:
    """A cpio archive in the 'newc' format: (path, mode, data); data b'' for a folder."""
    out = bytearray()
    for ino, (name, mode, data) in enumerate([*entries, ("TRAILER!!!", 0, b"")], 1):
        encoded = name.encode() + b"\0"
        fields = (ino, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(encoded), 0)
        out += ("070701" + "".join(f"{v:08X}" for v in fields)).encode() + encoded
        out += b"\0" * (-len(out) % 4)
        out += data
        out += b"\0" * (-len(out) % 4)
    return bytes(out)


def unix_text(path: Path) -> bytes:
    return path.read_bytes().replace(b"\r\n", b"\n")


def write_initrd(original: Path, output: Path, keys: Path, zone: str) -> str:
    """Write the new initrd. Returns the tag of this build's completion line."""
    stamp = secrets.token_hex(16)
    preseed = unix_text(HERE / "preseed.cfg").replace(b"@SETUP_STAMP@", stamp.encode())
    preseed = preseed.replace(b"@TIME_ZONE@", zone.encode("ascii"))
    plain, folder, secret = 0o100644, 0o040755, 0o100600
    extra = newc(
        [
            ("preseed.cfg", plain, preseed),
            ("vmfiles", folder, b""),
            ("vmfiles/setup.sh", plain, unix_text(HERE / "setup.sh")),
            ("vmfiles/authorized_keys", plain, unix_text(keys / "harness_ed25519.pub")),

            (
                "vmfiles/add_harness_account.sh",
                plain,
                unix_text(HERE / "add_harness_account.sh"),
            ),
            (
                "vmfiles/harness_account_key.pub",
                plain,
                unix_text(keys / "harness-account_ed25519.pub"),
            ),
            ("vmfiles/ssh_host_ed25519_key", secret, unix_text(keys / "vm_host_ed25519")),
            ("vmfiles/ssh_host_ed25519_key.pub", plain, unix_text(keys / "vm_host_ed25519.pub")),
        ]
    )
    with open(output, "xb") as out:
        with open(original, "rb") as source:
            shutil.copyfileobj(source, out)
        out.write(gzip.compress(extra))
    return stamp
