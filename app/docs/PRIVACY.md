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
- The model's computer: its disk with all its files, also those you sent it.
- Files the model sent you, until you delete them. Checkpoints keep a copy.
- A record of the places the model's computer connected to: names, addresses,
  times and amounts of data, not the contents.
- Checkpoints of a run, and daily backup copies.
- Settings, fault logs, and the data of the program window's browser part,
  including its crash files.
- If you use remote access: which devices have access, the name and browser of
  each, when it was last used and what was done with it, and where its
  notifications are sent.

All of this is in %LOCALAPPDATA%\Persistence Harness and in the folders you
chose during setup. The program does not encrypt it. Anyone who can use your
Windows account, or read your disk, can read it. Turn on Windows' own disk
encryption if that matters to you.

## What leaves your PC

**Setting up.** Nothing is downloaded before you press the button that says how
much it downloads. Then the parts come from their makers: GitHub, Hugging Face,
Debian, the QEMU Windows download site (qemu.weilnetz.de) and, if needed,
Microsoft, and from other servers these pass you on to. The same holds when you
add a model later. Like any website, they see your internet address and what you
downloaded. The model's computer is built without internet.

**Dictation (only if you add a speech model).** What you say is turned into text
on your PC. When you dictate from a phone, the sound goes from the phone to your
PC through Tailscale. It is sent nowhere else, and it is not kept: the program
holds it in memory until it has become text. Your browser keeps the text in the
box, like all you type there, until you send or delete it. Adding a speech model
downloads it from Hugging Face, and its program from the Python Package Index
(pypi.org).

**An engine of your own.** If you use a server that already runs, or your own
engine program, it receives everything the model reads and writes. This program
does not control what that engine keeps or sends on; its maker's terms apply. A
key you give for it is kept in Windows' protected storage.

**New versions.** This version does not look for new ones and does not contact
anybody about them. You find them on the program's page at GitHub:
https://github.com/bricehoehn/persistence-harness/releases

**Notifications on a phone (off unless you switch them on there).** To wake a
phone whose page is closed, the program sends an empty message to the push
service of that phone's browser: Apple, Google, Mozilla or Microsoft. The
message has no text. The service learns that your PC sent something to that
device, when and how urgent it was, your internet address, and that it came from
this program. What it is about, the phone asks your PC itself, through
Tailscale. The notification never shows the text of a message, but it can show
the name of a run on a locked screen.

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
- Only devices signed in to Tailscale with the same account as this PC are let
  in. Each must first be allowed by you, or give a code from you.
- A device you added can do everything you can do at the PC, also add and remove
  other devices. If you lose one, remove it at the PC or on another device: it is
  shut out at once. Remove it in Tailscale too.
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
- You can delete runs and checkpoints in the program, and you can delete the folders.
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
