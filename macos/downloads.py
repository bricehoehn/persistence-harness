"""Immutable inputs for first launch and release builds."""
import hashlib
import os
import subprocess
import tempfile
from pathlib import Path


def intact(path, digest, size=None):
    if not path.is_file() or path.is_symlink() or (size is not None and path.stat().st_size != size):
        return False
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha512" if len(digest) == 128 else "sha256").hexdigest() == digest


def fetch(url, dest, digest, size=None):
    if intact(dest, digest, size):
        return
    if not url.startswith("https://"):
        raise ValueError("Only HTTPS downloads are allowed.")
    dest.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as file:
        temp = Path(file.name)
    try:
        cmd = ["/usr/bin/curl", "-q", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
               "--retry", "2", "--connect-timeout", "20", "--speed-limit", "512", "--speed-time", "90"]
        if url.startswith("https://ghcr.io/v2/homebrew/"):
            # Public anonymous GHCR bottle request.
            cmd += ["-H", "Authorization: Bearer QQ=="]
        if size:
            cmd += ["--max-filesize", str(size)]
        subprocess.run([*cmd, "-o", str(temp), url], check=True, timeout=3600)
        if not intact(temp, digest, size):
            raise ValueError(f"File verification failed for {dest.name}.")
        temp.replace(dest)
    finally:
        temp.unlink(missing_ok=True)
