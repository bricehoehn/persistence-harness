"""Windows hypervisor settings shared by setup and the stand-alone VM builder."""

import re
from pathlib import Path

# QEMU 11.1 can expose Intel VMX to the firmware under WHPX even though
# the guest cannot configure it. Keep hardware acceleration on the host.
# Keep the WHPX branch in start.ps1 in sync.
CPU = "max,-vmx"


def pause_reason(log: Path) -> str:
    """QEMU can pause on a virtual processor fault without exiting.

    Setup starts a fresh log per attempt. The whole of it is searched: whatever QEMU
    says after the fault, and however it words the rest of the line, a pause is found."""
    try:
        match = re.search(rb"Unexpected VP exit code(?:\s+([0-9]+))?", log.read_bytes(), re.I)
    except OSError:
        return ""
    if not match:
        return ""
    code = f" {match[1].decode('ascii')}" if match[1] else ""
    return f"Windows paused the virtual machine (WHPX: Unexpected VP exit code{code}). See {log.name}."
