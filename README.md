# Persistence Harness for Windows

A program that runs an AI model on your own PC. The model keeps a memory of what
it does. You can write to it, watch it and stop it. If you wish, it gets a virtual
computer of its own inside your PC, with internet access.

**Download:** the installer is on the
[releases page](https://github.com/bricehoehn/persistence-harness/releases).

## What the PC needs

- Windows 11.
- 80 GB of free disk space.
- Recommended: 48 GB of memory and an NVIDIA graphics card with 12 GB. With less
  it may be slow or not fit.
- About 30 to 40 GB of downloads during setup. The model is the largest part. It
  is not included in the program.

It was measured on one PC only.

## Installing

You run the
installer (no administrator rights needed), and a guided setup of eleven steps
does the rest. It lists every download with its size, maker and licence and
starts only when you agree. The full steps are in [the how-to](app/docs/HOW-TO.md).

Windows may warn that the publisher is unknown, because the installer is not
signed. PCs with Smart App Control switched on block parts of it. Do not switch
that protection off for this.

## Safety, in plain words

- The model is an AI. It can be wrong.
- With its own computer it acts on its own: it can open websites and send
  messages. That goes out through your internet connection, and you are
  responsible for it.
- Its computer is separated from your files and cannot reach your home network.
  That lowers the risk. It does not remove it.
- There is a Stop button and an emergency stop. The emergency stop ends all runs
  that are working on the PC. Stopping cannot undo what was already done.
- Your data stays on your PC, unencrypted. The program sends no usage statistics
  to its author. See [privacy](app/docs/PRIVACY.md).

## Licence

Apache License 2.0, free of charge. Copyright 2026 Brice Hoehn. Parts made by others keep their own licences:
[third-party notices](app/docs/THIRD-PARTY.md).

## Not tried yet

It was tried on one PC with Windows 11 and a 12 GB NVIDIA card. Among what nobody
has tried: other graphics cards and smaller PCs, access from a phone, the big
model download, going back to a saved point, and runs over many hours. The full
list is in the how-to, part
[Not tried yet](app/docs/HOW-TO.md#10-not-tried-yet).

## Help

Questions and faults: https://github.com/bricehoehn/persistence-harness/issues
(public).

**A security fault:** report it privately. Open
https://github.com/bricehoehn/persistence-harness, click "Security", then "Report
a vulnerability". If that button is not there, open an issue that says only that
you found a security fault, and ask for a private way to send the details. Never
put details of a security hole, or private data, into a public issue.
