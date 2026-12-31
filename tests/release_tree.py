"""Inspect the Windows installer selection from Git without executing a Windows program."""
import json
import os
from pathlib import Path
import plistlib
import sys
import tempfile
import subprocess

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app/release"))
os.environ.setdefault("SYSTEMROOT", r"C:\Windows")  # Windows packager's default tool locations
import build


def main():
    info = plistlib.loads((ROOT / "macos/Info.plist").read_bytes())
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp)
        names = build.take_files("HEAD", tree)
        product = build.read_product(tree / "app/product.json")
        assert product.version == info["CFBundleShortVersionString"]
        assert f"--branch v{product.version} " in (ROOT / "MACOS.md").read_text(encoding="utf-8")
        assert product.version in (tree / "app/docs/FOR-AN-AI-HELPER.md").read_text(encoding="utf-8")
        assert info["CFBundleVersion"].isdecimal()
        assert not any(p.startswith("macos/") or p == "mac_window.py" for p in names)
        assert 'vm/whpx.py' in names
        for required in ("harness/peer_messages.py", "harness/shared_engine.py",
                         "app/second_machine.py", "ui/beside.py",
                         "ui/static/halves.js", "ui/static/second.js"):
            assert required in names, required
        assert not build.missing_modules(tree)
        assert build.open_points(tree, product, None) == ["choose --unsigned or --sign for the installer"]
        for version in (product.version, "9.0.0"):
            assert not build.open_points(tree, product._replace(version=version), None, unsigned=True)
        assert build.open_points(tree, product._replace(shown="preview"), None, unsigned=True)
        for path in tree.rglob("*.py"):
            compile(path.read_bytes(), str(path), "exec")
        print(product.version, len(names), "Windows installer inputs and release options checked.")
    for path in ("macos/dependencies.json", "macos/qemu.json"):
        for name, record in json.loads((ROOT / path).read_bytes()).items():
            assert record["url"].startswith("https://") and len(bytes.fromhex(record["sha256"])) == 32, name
    subprocess.run(["git", "-C", ROOT, "diff", "--check", "HEAD"], check=True)


if __name__ == "__main__":
    main()
