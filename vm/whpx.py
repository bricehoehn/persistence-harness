"""Windows hypervisor settings shared by setup and the stand-alone VM builder."""

import re
from pathlib import Path

# QEMU 11.1 can expose Intel VMX to the firmware under WHPX even though
# the guest cannot configure it. Keep hardware acceleration on the host.
# Keep the WHPX branch in start.ps1 in sync.
CPU = "max,-vmx"


def pause_reason(log: Path) -> str:
    """QEMU can pause on a virtual processor fault without exiting.

    Setup starts a fresh log per attempt. Bound the read, since installation
    polls once per second and a paused processor no longer produces output.
    """
    try:
        with log.open("rb") as stream:
            stream.seek(0, 2)
            stream.seek(max(0, stream.tell() - 16384))
            match = re.search(rb"WHPX:\s*Unexpected VP exit code\s+([0-9]+)", stream.read(16384), re.I)
    except OSError:
        return ""
    if not match:
        return ""
    code = match[1].decode("ascii")
    return f"Windows paused the virtual machine (WHPX: Unexpected VP exit code {code}). See {log.name}."
