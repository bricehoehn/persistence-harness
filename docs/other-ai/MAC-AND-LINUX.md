# What the Mac and Linux versions need beyond a merge

Tried on 28 December 2026, in copies that were thrown away. Nothing in those repositories was changed.

| Version | What was merged into it | Conflicts | Tests of the connection after the merge, run on Linux |
|---|---|---|---|
| Linux, `ludahomelab/persistence-harness-linux` at `9a0a3c5` | this repository's main | only `docs/DECISIONS.md` (and an earlier `docs/DESIGN.md`, moved since), because both repositories have a file of that name | all passed, and its own two Linux test files too |
| Mac, `techy702/persistence-harness` branch `macos-port` at `f58552c` | the same | none | all that were run passed: relay, runs, page, owner, off, training |
| Mac, `ludahomelab/persistence-harness-mac` | it is empty so far | | |

The branch for the Windows repository keeps its documents in `docs/other-ai`, so this conflict does not
come up when Linux later merges from Windows.

## Both

- **The packages.** PyNaCl, cffi and pycparser are three new lines in `requirements.txt`. Both installers
  read that file, so they come by themselves. There are ready wheels for Python 3.14 for Macs with Apple
  and with Intel chips, and for Linux on x86-64 and ARM. The next PyNaCl drops Intel Macs, so do not raise
  its version there without a look.
- **Keeping the keys.** `harness/windows_secret.py` already passes on to `harness/unix_runtime.py` in both.
  The connection uses it unchanged; one test does this with the real storage and passed in the Linux
  version. It is weaker than on Windows: the key to it is a file that any program of the same account can
  read.
- **The relay** is the same everywhere. Nothing to do.

## Linux

- Its page changes Windows words as it hands them out (`linux/words.py`). The one sentence here that names
  Windows, "Windows keeps it for your account on this PC.", is in its list already.
- The service that runs the harness has no limit on its network, so it reaches the relay. The limits of the
  model's machine stay as they are.
- A PC address in the examples (`http://192.168.1.20:8787`) fits, since the page speaks of the network.
- To be tried there: that its firewall, if one is set up on the VM, lets the harness out to the relay.

## Mac

- Commands of the model run on the same Mac, as another user in a sandbox that may not read `/Users` or
  the run's data. The folder of the connection is made so that only the owner's account can open it.
- The page there still says "Windows keeps it for your account on this PC." Change it with the others.
- The harness must be allowed to reach the relay if the Mac's own firewall asks.
- The tests of the connection passed on one of GitHub's Macs, with this repository's code and not with the
  port's own additions. To be tried on a real Mac: the installed port, its sandbox, and the page.
