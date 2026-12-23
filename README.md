# Persistence Harness for Windows

A program that runs an AI model on your own PC. The model keeps a memory of what
it does and goes on by itself. You can write to it, watch it and stop it. If you
wish, it gets a computer of its own inside your PC, with internet access.

![Live view: its thoughts, and a message that waits](app/docs/how-to/pictures/live-view.png)

**Download:** the installer is on the
[releases page](https://github.com/bricehoehn/persistence-harness/releases).

## What the PC needs

- Windows 11.
- Up to 80 GB of free disk space with a model of the list, and about 30 to 40 GB of
  downloads. The model is the largest part. It is not included in the program. A
  small model of your own needs far less.

## What it uses

It depends on the model you choose.

- **The program itself:** about 0.8 GB of memory.
- **The model:** about as much as its file is big, shared between the graphics card
  and the memory of the PC, plus some room for its context. A model with 1 billion
  parameters takes 1 to 2 GB. The models of the list take about 26 to 36 GB.
- **Its own computer, if it has one:** the memory you give it, 1 to 16 GB.

Measured with a model of 35 billion parameters and a context of 128,000 tokens, on
a PC with 64 GB of memory and an NVIDIA card with 12 GB: the card was full, and it
wrote about 75 to 85 tokens a second.

If a model is too big for your PC, the program says so before you add it.

## What you can do with it

- Read its thoughts as they come, and see the screen of its computer.
- Write to it, dictate, and send files of any kind. It can send you files back.
- Choose whether it knows of messages from the start, after your first one, or
  never.
- Save a checkpoint at any time, and take the run back to it.
- Switch its internet off and on.
- Use the models of the list, or a model file of your own.
- Use it from your phone or another computer, through Tailscale.

![The page of a new run](app/docs/how-to/pictures/new-run.png)

## Installing

1. Download the file that ends in "setup.exe" from the
   [releases page](https://github.com/bricehoehn/persistence-harness/releases) and
   open it. It needs no administrator rights.
2. Windows may show a blue box, "Windows protected your PC", because the
   installer is not signed. Click "More info", then "Run anyway", if you trust
   where the file came from. PCs with Smart App Control switched on block parts of
   the program. Do not switch that protection off for this.
3. The program opens with one page. The model, the drive and the AI's own
   computer are set for your PC already. The page lists every download with its
   size, maker and licence.
4. Read the terms, tick the box and click "Download ... and install". Nothing is
   downloaded before. Windows may ask once for an administrator; the program says
   why before it does.
5. You can close the window meanwhile. A notification says when it is ready. Then
   click "Start".

Have a model file already? Click "Use my own model" on that page. What is
there is not downloaded again. Answers to other questions are in
[Help](app/docs/HOW-TO.md), which is also in the program.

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

It was tried on one PC, with Windows 11 and a 12 GB NVIDIA card. Among what nobody
has tried:

- other graphics cards, PCs without one, and smaller PCs
- version 1.1.0 on a real phone
- the examples for engines and servers of your own

A model file of your own (.gguf, with llama.cpp) was tried and worked.

## Updating

The program does not look for new versions by itself. Download the newer installer
from the [releases page](https://github.com/bricehoehn/persistence-harness/releases)
and open it. Your runs, models and settings stay.

## Help

Questions and faults: https://github.com/bricehoehn/persistence-harness/issues
(public).

**A security fault:** report it privately. Open
https://github.com/bricehoehn/persistence-harness, click "Security", then "Report
a vulnerability". If that button is not there, open an issue that says only that
you found a security fault, and ask for a private way to send the details. Never
put details of a security hole, or private data, into a public issue.
