# The fork's own Windows installer

`.github/workflows/installer.yml` makes it on a Windows machine of GitHub and tries it there beside an
installer with the original's name. It publishes nothing.

## What keeps it apart from the original

`app/release/fork-product.json` gives the fork a name, an id and a publisher of its own.

| From | What follows |
|---|---|
| The name | The program folder, the data folder, the Start menu, the entry for "Start with Windows", the group of the firewall rules |
| The id | The entry in Windows' list of programs, the marks that keep two copies from opening at once, the update text |

- **Do not put these into `app/product.json`.** A copy that runs from the folder (`from-source`) finds its data
  by the name there. With another name it would open an empty data folder, and its runs would seem gone.
- There is no `update_address` and no `update_keys` in it. An installed copy then looks for no updates at all, so
  the original's are never offered to it either.
- The version has to be raised with the one in `app/product.json`. The installer goes by the number.

- The emergency stop of either copy ends every run on the PC, also those of the other copy.

## Tried

On GitHub's Windows machine, with the version 1.2.1 of this source and two installers of it, one with the fork's
name and one with the original's: installed side by side, opened, quit, installed again, removed
(`tests/installer/side_by_side.ps1`). Not tried: a real run, a model, the AI's own computer, a PC with Windows 11,
and the original's own installer.

## Before a first real release

1. `build.py --public` refuses `--product`. It has to take `fork-product.json`.
2. The texts in `app/docs` speak for the original's author: who gives the terms and the privacy statement, where
   to ask, where to report a security fault. They need the fork's own page, and the owner's yes to the wording.
3. `NOTICE` keeps "Copyright 2026 Brice Hoehn" and adds that this is a changed version, with work of ludahomelab
   and kajjeb. The copyright field of the programs and of the installer is made of the publisher alone today, which
   would leave the author out.
4. "Open the page" in Settings leads to the original's releases (`ui/static/settings.js`).
5. Night mode (`from-source/night.py`) is not in the installer. It finds its Python and its data by the folder it
   lies in, so it has to be made to fit first.

## The button "Update now", if it is wanted

It needs a key pair (RSA, 3072 bits). The public half stands in `update_keys`, the private half signs each
`update.json` (`app/release/sign.ps1`). Each text counts for 180 days, 730 at most, then it has to be signed again.
Whoever has the private half and can change a release can put a program on every PC that has the fork. Lost, it
means that installed copies cannot be updated by the button any more. The original keeps its key away from GitHub.
