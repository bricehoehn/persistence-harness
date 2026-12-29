# The fork's own Windows installer

`.github/workflows/installer.yml` builds it on a Windows machine of GitHub and tries it there. How a release is
made stands in [RELEASE.md](RELEASE.md).

## What keeps it apart from the original

`app/release/fork-product.json` gives the fork a name, an id, a page and an update key of its own.

| From | What follows |
|---|---|
| The name | The program folder, the data folder, the Start menu, the entry for "Start with Windows", the group of the firewall rules |
| The id | The entry in Windows' list of programs, the marks that keep two copies from opening at once, the update text |
| The page and the key | "Update now" takes only what lies on the fork's own releases page and is signed with the owner's key |

- **Do not put these into `app/product.json`.** That one stays the original's. A copy that runs from the folder
  (`from-source`) finds its data by the name there. With another name it would open an empty data folder, and its
  runs would seem gone. It looks for no updates, whatever stands there.
- An installed copy starts with an empty data folder. Nothing moves runs from one copy to the other.
- The emergency stop of either copy ends every run on the PC, also those of the other copy.

## What differs in the package

- **Texts:** `app/release/fork_texts.py` changes the terms, the privacy statement and the notices as it builds: who
  gives them, where to ask, where the files lie, and the credit to Brice Hoehn and kajjeb. The files in `app/docs` stay the
  original's. When the original changes one of those lines, the build stops until somebody has read it.
- **Night mode** is a switch under Settings, Application. The background host watches (`app/night_mode.py`), with
  the rules of `from-source/night.py`. A program of its own would keep every update and the uninstaller waiting.

## The update key

RSA, 3072 bits. The public half stands in `fork-product.json`. The secret half is the owner's alone: never ask for
it, and never put it on GitHub, not as a secret either, nor on a PC where an AI runs commands. If it is lost, installed
copies can no longer be updated by the button. A new key then needs a new installer, put in by hand.

The owner signs what GitHub built. So the signature guards against a changed release, not against a changed build:
who can merge into main can change what is signed next.
