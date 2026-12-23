# For agents working with this repository

You are helping a person with Persistence Harness: a program for Windows 11 that
runs a local AI model with a lasting memory, notes, messages and, if wanted, a
virtual machine of its own with internet access. The person watches it, writes to
it and stops it from a page on their own PC. Apache License 2.0.

Helping someone who uses the program: read
[app/docs/FOR-AN-AI-HELPER.md](app/docs/FOR-AN-AI-HELPER.md). It holds what the
PC needs, the main actions, the engines and where the installed files are. This
page does not repeat it.

## Where everything is in this repository

| Path | What it holds |
|---|---|
| `harness` | A run: contexts, memory, tools, archive, model server, stops |
| `ui` | The page |
| `vm` | The model's virtual machine and the limits on its network |
| `descriptions` | The text the model reads |
| `scripts`, `Emergency stop.cmd` | The emergency stop that works on its own |
| `app` | The Windows application: window, setup, installer |
| `app/docs` | How-to, licence, terms, privacy, parts made by others |

## Setting it up

To install the released program, use part 1 of
[app/docs/HOW-TO.md](app/docs/HOW-TO.md). The installer is on the releases page:
https://github.com/bricehoehn/persistence-harness/releases

## Connecting an engine

The three ways are in FOR-AN-AI-HELPER.md. From this source, connect a server
that already runs with [ENGINE-SETUP.md](ENGINE-SETUP.md).

## Never

- Never delete a run: not its folder, archive, backups, saved points or virtual
  disk, and never uninstall with "Delete my runs, models and machine too".
- Never change, skip or weaken the stops or the isolation: the stop files, the
  virtual machine, its network proxy and firewall rules, the local-only page. Do
  not put the page on the open internet.
- Never put private data into an issue or anywhere public: no archives, messages,
  keys, page addresses, logs or folder names with a person's name. A security
  fault is reported privately (see READ-ME in `app/docs`).
- Never start a run, accept the licence or terms, or press a stop without the
  person's yes. The emergency stop ends ALL runs on the PC.
- Never run it as administrator, and never switch off a protection of Windows to
  get past a problem.

## How to check that it works

Each step needs the person's yes.

1. With a server of your own, from the source:
   `python -m harness.endpoint --url <address> --model <name> --context <size> --probe`
   sends one made-up request and runs nothing.
2. Open the page and start a run. Words appear after the model has loaded.
3. Write a short message. It shows "Sent", later "Read". The model may not answer.
4. Stop with "Stop", "Stop everything". "Start" can be pressed again.

If a step fails, say what you saw. Do not repair it by changing stops, limits or
the person's data.
