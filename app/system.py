"""What this Windows has and lacks. It only looks: nothing is changed, installed or asked for.

A value that cannot be found out is None ("unknown"), never guessed. `python -m app.system`
prints the look as JSON (no user name, computer name or path in it).
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import subprocess
import sys
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from vm.private import PrivateError, private_folder

__all__ = ["PrivateError", "private_folder"]

try:
    import winreg
except ImportError:
    winreg = None

SYSTEM32 = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32"
WEBVIEW2 = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
RUNTIME_FILES = ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "msvcp140_1.dll")
FIRST_WINDOWS_11 = 22000
TRIAL = "cannot be known by looking: needs a short trial start of the machine"


def read_value(key: str, name: str, user: bool = False):
    """One registry value (64-bit view), or None."""
    if winreg is None:
        return None
    try:
        root = winreg.HKEY_CURRENT_USER if user else winreg.HKEY_LOCAL_MACHINE
        with winreg.OpenKey(root, key, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def windows() -> dict:
    base = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
    build = read_value(base, "CurrentBuildNumber")
    build = int(build) if str(build).isdigit() else None
    kind = read_value(base, "InstallationType")
    is11 = None if build is None or kind is None else kind == "Client" and build >= FIRST_WINDOWS_11
    return {
        "name": None
        if is11 is None
        else "Windows 11"
        if is11
        else "Windows Server"
        if kind != "Client"
        else "Windows 10 or older",
        "windows_11": is11,
        "edition": read_value(base, "EditionID"),
        "release": read_value(base, "DisplayVersion"),
        "build": build,
        "update": read_value(base, "UBR"),
        "64_bit": sys.maxsize > 2**32 or "PROCESSOR_ARCHITEW6432" in os.environ,
        "architecture": os.environ.get("PROCESSOR_ARCHITEW6432")
        or os.environ.get("PROCESSOR_ARCHITECTURE"),
    }


def smart_app_control() -> str | None:
    """ "off", "on", "evaluation" or None."""
    state = read_value(
        r"SYSTEM\CurrentControlSet\Control\CI\Policy", "VerifiedAndReputablePolicyState"
    )
    return {0: "off", 1: "on", 2: "evaluation"}.get(state)


def webview2() -> dict:
    """The WebView2 runtime, where Microsoft says to look for it."""
    for key, user in (
        (rf"SOFTWARE\WOW6432Node\{WEBVIEW2}", False),
        (rf"SOFTWARE\{WEBVIEW2}", False),
        (rf"Software\{WEBVIEW2}", True),
    ):
        version = read_value(key, "pv", user)
        if version and version != "0.0.0.0":
            return {"installed": True, "version": version}
    return {"installed": False if winreg else None, "version": None}


def vc_runtime(system32: Path = SYSTEM32) -> dict:
    """Microsoft's Visual C++ runtime (x64): the files the engine and memory search load."""
    if os.name != "nt":
        return {"installed": None, "missing": [], "version": None}
    missing = [f for f in RUNTIME_FILES if not (system32 / f).is_file()]
    version = read_value(r"SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64", "Version")
    return {
        "installed": not missing,
        "missing": missing,
        "version": str(version).lstrip("v") if version else None,
    }


def _run(args: list, timeout: float = 20) -> str | None:
    try:
        r = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def _hypervisor_answers() -> bool | None:
    """WHvGetCapability(HypervisorPresent): True means a hypervisor answers this program."""
    try:
        dll = ctypes.WinDLL(str(SYSTEM32 / "WinHvPlatform.dll"))
        value, size = ctypes.c_uint64(0), ctypes.c_uint32(0)
        if dll.WHvGetCapability(0, ctypes.byref(value), 8, ctypes.byref(size)) != 0:
            return None
        return bool(value.value & 1)
    except (OSError, AttributeError):
        return None


def _hypervisor_running() -> bool | None:
    out = _run(
        [
            str(SYSTEM32 / "WindowsPowerShell" / "v1.0" / "powershell.exe"),
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "(Get-CimInstance Win32_ComputerSystem).HypervisorPresent",
        ]
    )
    return {"True": True, "False": False}.get((out or "").strip())


def virtualisation(
    firmware_flag=None, answers=_hypervisor_answers, running=_hypervisor_running
) -> dict:
    """Whether the processor's virtualisation is on, as far as looking can tell. Whether the
    machine really starts is only known by starting it, which this never does."""
    if firmware_flag is None and os.name == "nt":

        firmware_flag = bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(21))
    platform = answers()
    if firmware_flag or platform:
        processor = "on"
    else:
        state = running()
        processor = "unknown" if state is None else "on" if state else "off"
    return {
        "processor": processor,
        "hypervisor_platform_answers": platform,
        "machine_can_start": TRIAL,
    }


def openssh_client(system32: Path = SYSTEM32) -> dict:
    ssh = system32 / "OpenSSH"
    return {"installed": (ssh / "ssh.exe").is_file() and (ssh / "ssh-keygen.exe").is_file()}





class Signature(NamedTuple):
    ok: bool
    signer: str | None
    reason: str


class _FILE_INFO(ctypes.Structure):
    _fields_ = [
        ("cbStruct", wintypes.DWORD),
        ("path", wintypes.LPCWSTR),
        ("hFile", wintypes.HANDLE),
        ("subject", ctypes.c_void_p),
    ]


class _TRUST_DATA(ctypes.Structure):
    _fields_ = [
        ("cbStruct", wintypes.DWORD),
        ("policy", ctypes.c_void_p),
        ("sip", ctypes.c_void_p),
        ("ui", wintypes.DWORD),
        ("revocation", wintypes.DWORD),
        ("choice", wintypes.DWORD),
        ("file", ctypes.POINTER(_FILE_INFO)),
        ("action", wintypes.DWORD),
        ("state", wintypes.HANDLE),
        ("url", wintypes.LPCWSTR),
        ("flags", wintypes.DWORD),
        ("context", wintypes.DWORD),
        ("settings", ctypes.c_void_p),
    ]


class _PROVIDER_CERT(ctypes.Structure):
    _fields_ = [("cbStruct", wintypes.DWORD), ("cert", ctypes.c_void_p)]


def signature(path: Path) -> Signature:
    """WinVerifyTrust on the file's embedded signature, with revocation looked up, and the
    signer's name from the same verified chain."""
    if os.name != "nt":
        return Signature(False, None, "signatures can only be checked on Windows")
    trust = ctypes.WinDLL(str(SYSTEM32 / "wintrust.dll"))
    crypt = ctypes.WinDLL(str(SYSTEM32 / "crypt32.dll"))
    trust.WinVerifyTrust.argtypes = [wintypes.HWND, ctypes.c_void_p, ctypes.c_void_p]
    trust.WinVerifyTrust.restype = ctypes.c_long
    trust.WTHelperProvDataFromStateData.argtypes = [wintypes.HANDLE]
    trust.WTHelperProvDataFromStateData.restype = ctypes.c_void_p
    trust.WTHelperGetProvSignerFromChain.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.BOOL,
        wintypes.DWORD,
    ]
    trust.WTHelperGetProvSignerFromChain.restype = ctypes.c_void_p
    trust.WTHelperGetProvCertFromChain.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    trust.WTHelperGetProvCertFromChain.restype = ctypes.POINTER(_PROVIDER_CERT)
    crypt.CertGetNameStringW.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.LPWSTR,
        wintypes.DWORD,
    ]


    action = (ctypes.c_ubyte * 16).from_buffer_copy(
        bytes.fromhex("6bc5aa0044cdd0118cc200c04fc295ee")
    )
    info = _FILE_INFO(ctypes.sizeof(_FILE_INFO), str(Path(path).absolute()), None, None)
    data = _TRUST_DATA(
        cbStruct=ctypes.sizeof(_TRUST_DATA),
        ui=2,
        revocation=1,
        choice=1,
        file=ctypes.pointer(info),
        action=1,
    )
    no_window = wintypes.HWND(-1)
    status = trust.WinVerifyTrust(no_window, ctypes.byref(action), ctypes.byref(data))
    signer = None
    try:
        provider = trust.WTHelperProvDataFromStateData(data.state) if data.state else None
        chain = trust.WTHelperGetProvSignerFromChain(provider, 0, False, 0) if provider else None
        cert = trust.WTHelperGetProvCertFromChain(chain, 0) if chain else None
        if cert:
            name = ctypes.create_unicode_buffer(256)
            crypt.CertGetNameStringW(cert.contents.cert, 4, 0, None, name, len(name))
            signer = name.value or None
    finally:
        data.action = 2
        trust.WinVerifyTrust(no_window, ctypes.byref(action), ctypes.byref(data))
    if status == 0:
        return Signature(True, signer, "signature valid")
    code = status & 0xFFFFFFFF
    why = {
        0x800B0100: "the file is not signed",
        0x80096010: "the file was changed after signing",
        0x800B0109: "the certificate is from no trusted authority",
        0x800B010C: "the certificate was revoked",
        0x80092013: "revocation could not be checked (no connection?)",
        0x800B0101: "the certificate has expired",
    }.get(code, "Windows does not trust it")
    return Signature(False, signer, f"{why} (0x{code:08X})")


def file_version(path: Path) -> tuple[str | None, tuple]:
    """(product name, file version) from a program's version resource; (None, ()) without."""
    if os.name != "nt":
        return None, ()
    version = ctypes.WinDLL(str(SYSTEM32 / "version.dll"))
    size = version.GetFileVersionInfoSizeW(str(path), None)
    block = ctypes.create_string_buffer(size or 1)
    if not size or not version.GetFileVersionInfoW(str(path), 0, size, block):
        return None, ()
    at, length = ctypes.c_void_p(), wintypes.UINT()

    def query(key: str) -> bool:
        return bool(version.VerQueryValueW(block, key, ctypes.byref(at), ctypes.byref(length)))

    numbers: tuple = ()
    if query("\\"):
        high, low = (wintypes.DWORD * 4).from_address(at.value)[2:4]
        numbers = (high >> 16, high & 0xFFFF, low >> 16, low & 0xFFFF)
    name = None
    if query("\\VarFileInfo\\Translation") and length.value:
        language, page = (wintypes.WORD * 2).from_address(at.value)
        if query(f"\\StringFileInfo\\{language:04x}{page:04x}\\ProductName") and length.value:
            name = ctypes.wstring_at(at.value)
    return name, numbers




ADMIN_STEP = Path(__file__).with_name("admin_step.ps1")
WALLS = Path(__file__).resolve().parents[1] / "vm" / "walls.ps1"
POWERSHELL = SYSTEM32 / "WindowsPowerShell" / "v1.0" / "powershell.exe"
QUOTES = "'\"\u2018\u2019\u201a\u201b\u201c\u201d\u201e"
PARTS_OF_STEP = {1: "runtime", 2: "hypervisor", 4: "openssh", 8: "firewall"}
RESTART, REFUSED, CHANGED, NOT_ADMIN, CANCELLED = 64, 100, 101, 102, 1223


@dataclass(frozen=True)
class AdminStep:
    """What is missing and asked of an administrator. Full paths only: the person who
    approves may be another account, whose folders differ."""

    runtime: Path | None = None
    hypervisor: bool = False
    openssh: bool = False
    machine: Path | None = None
    group: str | None = None
    qemu: str | None = None
    home_address: str | None = None

    def arguments(self, walls: Path = WALLS) -> list[tuple[str, str | None]]:
        given: list[tuple[str, str | None]] = []
        if self.runtime:
            given.append(("Runtime", str(self.runtime)))
        given += [
            (n, None)
            for n, on in (("Hypervisor", self.hypervisor), ("OpenSsh", self.openssh))
            if on
        ]
        if self.machine or self.group or self.qemu:
            given += [
                ("Walls", str(walls)),
                ("WallsSha256", hashlib.sha256(walls.read_bytes()).hexdigest()),
                ("Group", self.group or ""),
                ("Machine", str(self.machine or "")),
                ("Qemu", self.qemu or ""),
            ]
            if self.home_address:
                given.append(("HomeAddress", self.home_address))
        for name, value in given:
            if value is not None and any(c in QUOTES or c < " " for c in value):
                raise ValueError(f"{name} holds a quotation mark or control character: refused.")
        return given


class AdminResult(NamedTuple):
    status: str
    restart: bool
    failed: tuple
    message: str


def admin_plan(step: AdminStep) -> list[str]:
    """What the step would do, in plain words, as the script itself says it (-WhatIf: no
    administrator, nothing changed). ValueError: something given is refused."""
    line = [str(POWERSHELL), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass"]
    line += ["-File", str(ADMIN_STEP)]
    for name, value in step.arguments():
        line += [f"-{name}"] if value is None else [f"-{name}", value]
    done = subprocess.run(
        [*line, "-WhatIf"],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=60,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if done.returncode:
        raise ValueError(done.stdout.strip() or done.stderr.strip() or "the step was refused")
    return done.stdout.splitlines()


def admin_parameters(step: AdminStep, script: Path = ADMIN_STEP) -> str:
    """PowerShell's parameters for the elevated process. It reads the script once, compares
    its hash with the one taken now, and runs exactly the bytes it compared."""
    given = " ".join(f"-{n}" if v is None else f"-{n} '{v}'" for n, v in step.arguments())
    if any(c in QUOTES for c in str(script)):
        raise ValueError("The application's folder name holds a quotation mark: refused.")
    want = hashlib.sha256(script.read_bytes()).hexdigest()
    command = "\n".join(
        (
            "trap { exit 103 }",
            "$ErrorActionPreference = 'Stop'",
            f"$bytes = [IO.File]::ReadAllBytes('{script}')",
            "$sha = [Security.Cryptography.SHA256]::Create()",
            "$hash = -join ($sha.ComputeHash($bytes) | % { $_.ToString('x2') })",
            f"if ($hash -ne '{want}') {{ exit {CHANGED} }}",
            f"& ([scriptblock]::Create([Text.Encoding]::UTF8.GetString($bytes))) {given}",
            "exit $LASTEXITCODE",
        )
    )
    encoded = base64.b64encode(command.encode("utf-16-le")).decode("ascii")
    return f"-NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand {encoded}"


class _SHELL_EXECUTE(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("mask", wintypes.ULONG),
        ("window", wintypes.HWND),
        ("verb", wintypes.LPCWSTR),
        ("file", wintypes.LPCWSTR),
        ("parameters", wintypes.LPCWSTR),
        ("directory", wintypes.LPCWSTR),
        ("show", ctypes.c_int),
        ("instance", wintypes.HINSTANCE),
        ("id_list", ctypes.c_void_p),
        ("class_name", wintypes.LPCWSTR),
        ("class_key", wintypes.HKEY),
        ("hot_key", wintypes.DWORD),
        ("icon", wintypes.HANDLE),
        ("process", wintypes.HANDLE),
    ]


def _start_elevated(program: str, parameters: str) -> int:
    """Raise Windows' administrator question, run, wait. CANCELLED when it was declined."""
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]

    info = _SHELL_EXECUTE(
        size=ctypes.sizeof(_SHELL_EXECUTE),
        mask=0x40 | 0x100,
        verb="runas",
        file=program,
        parameters=parameters,
        directory=str(SYSTEM32),
        show=1,
    )
    if not shell.ShellExecuteExW(ctypes.byref(info)):
        return ctypes.get_last_error() or CANCELLED
    try:
        kernel.WaitForSingleObject(info.process, 0xFFFFFFFF)
        code = wintypes.DWORD()
        if not kernel.GetExitCodeProcess(info.process, ctypes.byref(code)):
            raise ctypes.WinError(ctypes.get_last_error())
        return code.value
    finally:
        kernel.CloseHandle(info.process)


def admin_step(step: AdminStep, start=None) -> AdminResult:
    """Ask once, for exactly this step. Call only after the user has read admin_plan and
    said yes. A declined question changes nothing and is not an error."""
    code = (start or _start_elevated)(str(POWERSHELL), admin_parameters(step))
    if code == CANCELLED:
        return AdminResult(
            "declined", False, (), "The administrator question was not approved. Nothing changed."
        )
    if code in (REFUSED, CHANGED, NOT_ADMIN):
        return AdminResult(
            "refused", False, (), "The step was refused before doing anything. Nothing changed."
        )
    if code & ~(RESTART | 15):
        return AdminResult("failed", False, (), f"The step ended unexpectedly ({code}).")
    failed = tuple(name for bit, name in PARTS_OF_STEP.items() if code & bit)
    restart = bool(code & RESTART)
    message = f"Not done: {', '.join(failed)}." if failed else "Done."
    if restart:
        message += " Restart the PC to finish."
    return AdminResult("failed" if failed else "done", restart, failed, message)


def look() -> dict:
    return {
        "windows": windows(),
        "smart_app_control": smart_app_control(),
        "webview2": webview2(),
        "vc_runtime": vc_runtime(),
        "virtualisation": virtualisation(),
        "openssh_client": openssh_client(),
    }


if __name__ == "__main__":
    sys.stdout.write(json.dumps(look(), indent=1) + "\n")
