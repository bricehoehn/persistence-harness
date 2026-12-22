# Persistence Harness

A program for Windows that gives a local AI model a continuing existence: memory across contexts, notes, a searchable archive of everything it wrote and did, pauses and alarms, mail, and, if you wish, a separate virtual machine of its own with internet access. You watch it, write with it, and stop it from a page in your browser.

**This is an early version, for people who are comfortable with Python and a command line.** There is no installer yet; one is being built.

## What is in here

| Folder | What it does |
|---|---|
| `harness` | The run itself: contexts, memory, tools, archive, model server, stops |
| `ui` | The page you watch and control it from (this PC only by default) |
| `vm` | The model's separate machine: building it, starting it, its network limits |
| `descriptions` | The text the model reads at the start of each context |
| `scripts` | The independent emergency stop |
| `app` | First parts of the coming Windows application |

## What you need

- Windows 11 and Python 3.12 or 3.14
- A model: either llama.cpp's `llama-server` with a model file, or any local server with an OpenAI-style interface ([ENGINE-SETUP.md](ENGINE-SETUP.md))
- For the memory search, an embedding model on disk. The harness never downloads it by itself.
- For the separate machine, QEMU and a machine image built with the files in `vm/build`

It was developed on a PC with 64 GB of memory and a 12 GB graphics card. Other hardware is untested.

## Set up

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item place.example.txt place.txt
```

Fill in `place.txt`, then make a run and open its page:

```powershell
.venv\Scripts\python -m harness.run --life "C:\Runs\first" --new
.venv\Scripts\python -m ui --life "C:\Runs\first" --open
```

The run's settings are in `life.toml` in its folder. Without `world = "vm"` the model has no machine and no internet access. To use the `.cmd` files, put the full path of the run's folder in a file named `LIFE.txt` beside them.

## Before you start one

- The model can be wrong. With a machine and internet access it can act on its own, including writing to people and websites. You are responsible for what it does.
- Start it with your normal Windows rights, never as administrator.
- `Emergency stop.cmd` stops **every** run it finds on the PC, not only one.
- Everything the model writes and does is kept in the run's folder, unencrypted. Do not share that folder without looking through it.
- The page's address holds its key. Do not put the page on the open internet.

## State of this version

The automated tests are not part of this repository. This copy was made from a development version. The parts under `app` are unfinished, and setup on a clean PC has not been tested yet.

## Licence

Copyright 2026 the Persistence Harness authors. Licensed under the [Apache License 2.0](LICENSE): you may use, change and share it, also commercially, as long as you keep the notices. It comes without any warranty.

## Parts made by others

The two chat templates in `harness/templates` are derived from Qwen's and changed. See [THIRD-PARTY.md](THIRD-PARTY.md).
