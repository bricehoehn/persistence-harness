# Persistence Harness

> **This is a changed version (a fork)** of [Persistence Harness by Brice Hoehn](https://github.com/bricehoehn/persistence-harness),
> with work of ludahomelab and kajjeb. Brice Hoehn did not make it and does not support it. It has a Windows installer of
> its own, "Luda Persistence Harness". That installs beside the original, with a data folder of its own. The original's
> installer is on [the original's releases page](https://github.com/bricehoehn/persistence-harness/releases).

A program that lets an AI model go on by itself, with a memory of what it does. The
model runs on your own PC. You can also use a cloud model, with a key of your own,
with your ChatGPT plan or through your own Claude Code. You can write to it, watch
it and stop it. If you wish, it gets a computer of its own inside your PC, with
internet access.

![Live view: its thoughts, and a message that waits](app/docs/how-to/pictures/live-view.png)

- **Windows 11** — [Download the latest Windows installer of this version](https://github.com/ludahomelab/persistence-harness/releases/latest).
- **Mac with Apple Silicon** — [Mac download and build instructions of the original](MACOS.md) for macOS 14 or later. The app uses a local model server. The disk image is not notarized by Apple.

Both launchers use the same harness. A change to this repository does not update an installed copy.

## What the Windows PC needs

- Windows 11.
- **You do not have to download a model.** Use one that you have already, or a server that
  runs one on your PC. Setup then downloads about 1 to 2 GB.
- If you want one of the models that setup offers, that is about 26 to 35 GB more.
- Its own computer is your choice, too. It is about 4 GB more to download, and takes 10 GB
  of disk space or more.

## What it uses

It depends on the model you choose.

- **The program itself:** about 0.8 GB of memory.
- **A cloud model:** none on your PC. It costs money at its provider.
- **A model on your PC:** about as much as its file is big, shared between the graphics card
  and the memory of the PC, plus some room for its context. A model with 1 billion
  parameters takes 1 to 2 GB. The models of the list take about 26 to 36 GB.
- **Its own computer, if it has one:** the memory you give it, at least 1 GB.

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
- Use a cloud model of Claude, OpenAI, Google, xAI, DeepSeek, Mistral or OpenRouter, or
  one at another address. With a key, a daily limit is on from the start.
- Use your Claude plan through the Claude Code that you installed and signed in to.
  Read [Help](app/docs/HOW-TO.md#how-do-i-use-my-claude-plan) first, also on Anthropic's rules.
- Choose the model, the context size, and how much of your PC its own computer gets. You
  can change all of them later, while the run is stopped.
- See the time, tokens, messages and tools of a run in numbers and graphs, and compare
  your runs.
- Use it from your phone or another computer, through Tailscale.

![The page of a new run](app/docs/how-to/pictures/new-run.png)

## Installing

1. Download the file that ends in "setup.exe" from the
   [releases page](https://github.com/ludahomelab/persistence-harness/releases) and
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
- Your runs are kept on your PC, unencrypted. With a model on your PC the program
  sends your messages and its thoughts to nobody. With a cloud model, all that the
  model reads, thinks and does goes to its provider, who keeps it by its own rules.
- The program sends no usage statistics to its author. See [privacy](app/docs/PRIVACY.md).

## Licence

Apache License 2.0, free of charge. Copyright 2026 Brice Hoehn, changed by ludahomelab and kajjeb. Parts
made by others
keep their own licences: [third-party notices](app/docs/THIRD-PARTY.md).

## Not tried yet

It was tried on one PC, with Windows 11 and a 12 GB NVIDIA card. Among what nobody
has tried:

- other graphics cards, PCs without one, and smaller PCs
- the program on a real phone
- cloud models with a key of your own. They were tested with stand-ins on the PC only
- the examples for engines and servers of your own

A model file of your own (.gguf, with llama.cpp) was tried and worked.

## Updating

An installed copy looks for new versions here, tells you when there is one, and installs it
when you click "Update now". Your runs, models and settings stay. You can switch the
looking off under "Settings", "Application".

An installed copy of the original keeps looking at the original's page, and is not changed by this version.

## Help

Questions and faults of this version: https://github.com/ludahomelab/persistence-harness/issues
(public). Please do not send them to Brice Hoehn.

**A security fault:** report it privately. Open
https://github.com/ludahomelab/persistence-harness, click "Security", then "Report
a vulnerability". If that button is not there, open an issue that says only that
you found a security fault, and ask for a private way to send the details. Never
put details of a security hole, or private data, into a public issue.
