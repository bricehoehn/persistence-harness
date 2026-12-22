"""The harness's own account on the model's machine (Settings.vm_harness_user): what
vm/build/add_harness_account.sh makes, and the check that it is so, made through the account
itself (scripts/add_harness_account.py after making it; world_tools.account_check at each start).
The check can only show what the machine answers: root there (the model has sudo) could make
any answer. It is never a reason for the harness to trust the machine more; a difference is
said to the owner (host log, ALERT.txt), never hidden."""

from __future__ import annotations

import re



ACCOUNT, MODEL_ACCOUNT, KEY_NAME = "harness", "user", "harness-account_ed25519"

KEY = re.compile(r"ssh-ed25519 [A-Za-z0-9+/]+={0,2}( [A-Za-z0-9._@-]+)?")
KEYS_FILE = "/var/lib/{a}/.ssh/authorized_keys"


KEY_OPTIONS = 'restrict,port-forwarding,permitlisten="127.0.0.1:3128"'
SUDO_FILE = "/etc/sudoers.d/{a}"
SSHD_FILE = "/etc/ssh/sshd_config.d/10-harness.conf"
CHANGED = (
    "/etc/passwd",
    "/etc/group",
    "/etc/shadow",
    "/etc/gshadow",
    "/var/log/harness-account.log",
)


def files(a: str) -> list[str]:
    """Every file the script makes or changes, and no other."""
    return [KEYS_FILE.format(a=a), SUDO_FILE.format(a=a), SSHD_FILE, *CHANGED]


def sudo_text(a: str, m: str) -> str:
    return (
        f"# Account used by the harness for its own commands: as {m} for {m}'s files, as root "
        f"for the rest.\nDefaults:{a} !use_pty\n{a} ALL=({m},root) NOPASSWD: /usr/bin/env\n"
    )



SSHD_SHA = "6fc1b1a16505b07b0d90caa47004b8d9398b41a823b7899c885e120c5859c585"
EFFECTIVE = {
    "permitrootlogin": "no",
    "passwordauthentication": "no",
    "kbdinteractiveauthentication": "no",
    "permitemptypasswords": "no",
    "pubkeyauthentication": "yes",
    "authenticationmethods": "publickey",
    "x11forwarding": "no",
    "allowagentforwarding": "no",
    "allowstreamlocalforwarding": "no",
    "permittunnel": "no",
    "gatewayports": "no",
    "allowtcpforwarding": "remote",
    "permitlisten": "127.0.0.1:3128",
    "permitopen": "none",
}
SECTIONS = (
    "pw",
    "home",
    "id",
    "as",
    "root",
    "uids",
    "keys",
    "sudo",
    "rules",
    "readme",
    "user",
    "effective",
    "sha",
    "end",
)


def check_command(a: str, m: str) -> str:
    """Check from the separate login. A failing command must not reach the end marker."""
    if not all(re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", name) for name in (a, m)):
        raise ValueError("unsupported account name")
    root = "/usr/bin/sudo -n /usr/bin/env -i"
    return (
        f"set -e; echo '@@pw'; /usr/bin/getent passwd {a}; echo '@@home'; "
        f"/usr/bin/stat -c '%U %a %n' /var/lib/{a} /var/lib/{a}/.ssh; "
        f"echo '@@id'; /usr/bin/id -un; echo '@@as'; /usr/bin/sudo -n -u {m} /usr/bin/env -i "
        f"/usr/bin/id -un; echo '@@root'; {root} /usr/bin/id -un; "
        f"echo '@@uids'; /usr/bin/id -u; /usr/bin/id -u {m}; "
        f"echo '@@keys'; /bin/cat {KEYS_FILE.format(a=a)}; "
        f"echo '@@sudo'; {root} /bin/cat {SUDO_FILE.format(a=a)}; "
        f"echo '@@rules'; {root} /usr/bin/find /etc/sudoers.d "
        "-mindepth 1 -maxdepth 1 -printf '%f\\n'; "
        "echo '@@readme'; "
        f"if {root} /usr/bin/test -e /etc/sudoers.d/README; then "
        f"{root} /bin/cat /etc/sudoers.d/README; fi; "
        f"echo '@@user'; {root} /bin/cat {SUDO_FILE.format(a=m)}; "
        f"for file in /etc/ssh/sshrc /etc/ld.so.preload; do "
        f'{root} /usr/bin/test ! -e "$file"; {root} /usr/bin/test ! -L "$file"; done; '
        f"echo '@@effective'; {root} /usr/sbin/sshd -T -C user={a},host=10.0.2.2,addr=10.0.2.2; "
        f"echo '@@sha'; {root} /usr/bin/sha256sum {' '.join(files(a))}; echo '@@end'"
    )


def parts(output: str) -> dict[str, str]:
    """Require the complete ordered reply. Never let a later section replace an earlier one."""
    if not output.startswith("@@pw\n") or not output.endswith("@@end\n"):
        return {}
    chunks = re.split(r"^@@([^\n]*)\n", output, flags=re.MULTILINE)
    if tuple(chunks[1::2]) != SECTIONS:
        return {}
    return dict(zip(SECTIONS, chunks[2::2], strict=True))


def _policy(got, a, m):
    wrong = []
    names = sorted(got["rules"].splitlines())
    if names not in (sorted([a, m]), sorted(["README", a, m])):
        wrong.append("unexpected list of sudoers.d entries")

    if any(
        line and (not line.startswith("#") or line.startswith("#include"))
        for line in map(str.strip, got["readme"].splitlines())
    ):
        wrong.append("unexpected rule in sudoers.d/README")
    if got["user"] != (
        f"{m} ALL=(ALL:ALL) NOPASSWD: ALL\n"
        'Defaults env_keep += "http_proxy https_proxy no_proxy HTTP_PROXY HTTPS_PROXY NO_PROXY"\n'
    ):
        wrong.append("the model's sudo rule differs from setup")
    effective = {}
    for line in got["effective"].splitlines():
        if fields := line.split():
            effective.setdefault(fields[0], []).extend(fields[1:])
    for name, want in {**EFFECTIVE, "allowusers": f"{m} {a}"}.items():
        if effective.get(name) != want.split():
            wrong.append(f"sshd {name} differs or is missing")
    return wrong


def _digests(got, key, a, m):
    from hashlib import sha256

    entries = [line.partition("  ") for line in got["sha"].splitlines()]
    if sorted(path for _, _, path in entries) != sorted(files(a)) or not all(
        re.fullmatch(r"[0-9a-f]{64}", digest) for digest, _, _ in entries
    ):
        return ["the check did not give one sha256 for each expected file and no other"]
    actual = {path: digest for digest, _, path in entries}
    expected = {
        SSHD_FILE: SSHD_SHA,
        KEYS_FILE.format(a=a): sha256(f"{KEY_OPTIONS} {key}\n".encode()).hexdigest(),
        SUDO_FILE.format(a=a): sha256(sudo_text(a, m).encode()).hexdigest(),
    }
    return [
        f"{path} has a different sha256" for path, want in expected.items() if actual[path] != want
    ]


def check(output: str, key: str, a: str, m: str) -> list[str]:
    """Differences in the machine's reply. Never quote arbitrary guest data in the report."""
    got = parts(output)
    if not got:
        return ["the check's answer did not come whole or its sections were out of order"]
    wrong = []
    for what, want in (("id", a), ("as", m), ("root", "root")):
        if got[what] != f"{want}\n":
            wrong.append(f"{what}: expected {want!r}")
    if not KEY.fullmatch(key) or got["keys"] != f"{KEY_OPTIONS} {key}\n":
        wrong.append(f"{KEYS_FILE.format(a=a)} does not hold exactly the key, marked {KEY_OPTIONS}")
    if got["sudo"] != sudo_text(a, m):
        wrong.append(f"{SUDO_FILE.format(a=a)} does not hold exactly the rule the script writes")
    pw = got["pw"].removesuffix("\n").split(":")
    uids = got["uids"].splitlines()
    if (
        len(pw) != len(("name", "password", "uid", "gid", "comment", "home", "shell"))
        or pw[0] != a
        or pw[5:] != [f"/var/lib/{a}", "/bin/sh"]
        or len(uids) != len((a, m))
        or not all(re.fullmatch("[1-9][0-9]{0,9}", uid) for uid in uids)
        or uids[0] != pw[2]
        or uids[0] == uids[1]
    ):
        wrong.append("unexpected account line or missing, invalid or shared numeric user id")
    if got["home"] != f"root 755 /var/lib/{a}\nroot 755 /var/lib/{a}/.ssh\n":
        wrong.append(f"/var/lib/{a} and its .ssh are not root's with mode 755")
    return wrong + _policy(got, a, m) + _digests(got, key, a, m)


def made_or_found(said: str, a: str) -> str:
    """What the script's own lines say of the account, in words for the owner. (What a startup file
    of the login prints stands among them: both said, or neither, is not known.)"""
    made = re.search(rf"^\S+ account made: {a}:", said, re.MULTILINE)
    found = re.search(rf"^\S+ account {a} was there: ", said, re.MULTILINE)
    if bool(made) == bool(found):
        return "whether the script made the account or found it there is not known"
    return "the script made the account" if made else "the script found the account there"
