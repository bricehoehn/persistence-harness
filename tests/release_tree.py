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
        assert not build.missing_modules(tree)
        problems = build.open_points(tree, product, None)
        if problems != ["nothing is signed: no --sign command"]:
            raise SystemExit(problems)
        if product.version not in build.UNSIGNED:
            assert any("unsigned" in p for p in build.open_points(tree, product, None, True))
        for path in tree.rglob("*.py"):
            compile(path.read_bytes(), str(path), "exec")
        print(product.version, len(names), "Windows installer inputs checked. Signing still required.")
    for path in ("macos/dependencies.json", "macos/qemu.json"):
        for name, record in json.loads((ROOT / path).read_bytes()).items():
            assert record["url"].startswith("https://") and len(bytes.fromhex(record["sha256"])) == 32, name
    subprocess.run(["git", "-C", ROOT, "diff", "--check", "HEAD"], check=True)


if __name__ == "__main__":
    main()
