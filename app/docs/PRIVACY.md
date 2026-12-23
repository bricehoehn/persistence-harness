# Privacy statement for Persistence Harness

Given by Brice Hoehn, the author.
Questions: https://github.com/bricehoehn/persistence-harness/issues

## In short

- There is no account. The author does not receive your messages, your files or
  what the model does.
- The program sends the author no usage statistics and no crash reports.
- Your data stays on your PC.
- But the model can use the internet. What it sends there leaves your PC.

## What is kept on your PC

- Everything in a run: your messages and the model's, what the model reads,
  writes and does, its notes and memory, and pictures of its computer's screen.
- The model's computer: its disk with all its files.
- A record of the places the model's computer connected to: names, addresses,
  times and amounts of data, not the contents.
- Saved points of a run, and daily backup copies.
- Settings, fault logs, and the data of the program window's browser part,
  including its crash files.
- If you use view-only links or remote access: which links and devices have
  access, what each calls itself, when it was last used and what was done with it.

All of this is in %LOCALAPPDATA%\Persistence Harness and in the folders you
chose during setup. The program does not encrypt it. Anyone who can use your
Windows account, or read your disk, can read it. Turn on Windows' own disk
encryption if that matters to you.

## What leaves your PC

**Setting up.** After you press "Download and install", setup downloads parts
from their makers: GitHub, Hugging Face, Debian, the QEMU Windows download site
(qemu.weilnetz.de) and, if needed, Microsoft, and from other servers these pass
you on to. Building the model's computer also uses Debian's servers. Like any
website, they see your internet address and what you downloaded.

**An engine of your own.** If you use a server that already runs, or your own
engine program, it receives everything the model reads and writes. This program
does not control what that engine keeps or sends on; its maker's terms apply. A
key you give for it is kept in Windows' protected storage.

**Looking for updates.** A version of the program that has an update address
looks there once a day and when you ask. The request carries the word "updater"
and nothing about you. The server sees your internet address, and whoever runs
it may keep a log of that. You can switch the daily look off in the menu of the
program's icon. A version without an update address makes no such request.

**What the model does.** If it has its own computer, the model can open web
pages, search, and send messages or mail. All of this goes through your internet
connection, and the other side sees your internet address. Anything the model
knows, including what you told it, could be in what it sends.

- Searches go to Wikipedia. A run's settings can name another search service;
  that service then receives the words searched for.
- With every page it fetches and every search, the program tells the website its
  own name, and nothing about you. Pages opened in the browser of the model's
  computer say what that browser says.
- Connections used for sending mail directly are limited in number.

**Services the program itself asks while the model's computer has internet.**

- Cloudflare (1.1.1.1) and Amazon (checkip.amazonaws.com) are asked what your
  public internet address is, again and again. This is used to keep the model
  away from your own home network.
- Cloudflare (1.1.1.1) and Quad9 (9.9.9.9) are used to look up the names of
  websites.

**A run without its own computer** has no web access.

**Your own model server.** If you connect your own model server, it must be on
this PC. It receives everything the model is given. What that server does with it
is up to that program.

## Remote access (off unless you switch it on)

Remote access uses Tailscale, a service of another company, with its own terms
and privacy statement. You install it and sign in yourself.

- The name of your PC in Tailscale, together with the name of your Tailscale
  network, is put into a public list of security certificates. Anyone can read
  that list.
- Only devices in your Tailscale network, and people you shared this PC with
  there, can reach the address. Each device must first be added at your PC.
- If something else on your PC is already served at the ordinary address, the
  program uses a second one, and your browser sends the key of your device to
  that other thing too. The program says so before you switch on.
- If you add the page to a phone as an app, it stores nothing of a run there.
- When the program is closed, the address is taken away. It comes back at the
  next start. It is also taken away when you sign out of Windows or shut down.
  After a crash or a power cut, or when Windows leaves too little time, the
  address stays set up. Then, from the start of the PC until this program runs
  again, another program or another user of the PC could answer on it and see
  what your devices send. Switching remote access off removes the address.
- If something else is served at the same name on another port, browsers send it
  the key of your device, too.

A view-only link or a view-only device can see the run's status, and, if you
allow it, the model's latest thoughts. Thoughts can quote messages and other
private things. Share with care and end it when it is no longer needed.

## Parts that may talk to their makers

- **The program window** uses Microsoft Edge WebView2, a part of Windows. The
  program switches off its website check and its crash reports. It still
  contacts Microsoft for its own updates and settings, and sends diagnostic data
  as set in Windows.
- **The memory search** uses Microsoft's ONNX Runtime. The program switches its
  usage reporting off. One first event may still be recorded by Windows'
  diagnostics before the switch takes effect.
- **In the model's computer**, Firefox's usage reporting is switched off. Other
  programs there, and anything the model installs, may contact their makers.
- **Windows, your virus scanner and Tailscale** act under their own rules.

## Other people's information

The model may come across information about other people on the internet, and it
keeps what it reads. You decide what your run is used for, and you are
responsible for that information.

## Deleting

- Uninstalling keeps your runs, models and the model's computer unless you tick
  "Delete my runs, models and machine too". It tells you what stays and how large
  it is.
- You can delete saved points in the program, and you can delete the folders.
- What the model has already sent elsewhere cannot be taken back from here.

## Questions and rights

The author does not hold your data, so he cannot look it up, correct it or delete
it for you. It is on your PC, in your hands. If you write to the project on
GitHub, what you write in an issue is public and GitHub's privacy statement
applies.

**A security fault:** report it privately. Open
https://github.com/bricehoehn/persistence-harness, click "Security", then "Report
a vulnerability". If that button is not there, open an issue that says only that
you found a security fault, and ask for a private way to send the details. Never
put details of a security hole, or private data, into a public issue.
