"""Make paste-home.yaml and paste-vps.yaml: the Compose files with relay.py inside them, for a web
page that takes one pasted text (Portainer, Dockge). They need Docker Compose 2.23.1 or later.

    python relay/paste.py          writes both
    python relay/paste.py --check  1 if a file differs from what it would write
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FILES = {"compose.yaml": "paste-home.yaml", "compose.vps.yaml": "paste-vps.yaml"}
MOUNT = "      - ./relay.py:/relay/relay.py:ro\n"
ENTRY = "    configs:\n      - source: relay-program\n        target: /relay/relay.py\n"
READ_ONLY = "    read_only: true\n"  # Compose cannot put a pasted file into a read-only container
BESIDE = "Put relay.py in the same folder. "


def pasted(name: str) -> str:
    text = (HERE / name).read_text("utf-8")
    program = (HERE / "relay.py").read_text("utf-8").replace("$", "$$")
    if text.count(MOUNT) != 1 or text.count(READ_ONLY) != 1 or BESIDE not in text.replace("\n# ", " "):
        raise SystemExit(f"{name} is not as this program expects it.")
    text = text.replace(BESIDE, "").replace(READ_ONLY, "")
    text = text.replace("    volumes:\n" + MOUNT, ENTRY + "    volumes:\n")
    lines = "".join(f"      {line}".rstrip() + "\n" for line in program.splitlines())
    head = f"# Made by relay/paste.py from {name} and relay.py. Paste the whole text.\n"
    return f"{head}{text}\nconfigs:\n  relay-program:\n    content: |\n{lines}"


def main() -> int:
    differ = 0
    for name, target in FILES.items():
        text, file = pasted(name), HERE / target
        if sys.argv[1:] == ["--check"]:
            differ |= not file.is_file() or file.read_text("utf-8") != text
        else:
            file.write_text(text, encoding="utf-8", newline="\n")
    return int(differ)


if __name__ == "__main__":
    sys.exit(main())
