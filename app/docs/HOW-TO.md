# Help

Every page explains itself: point at the small "i" beside a word. Here are the
questions that are left.

## How do I start?

1. Click "Run Management", then "New run". After setup you are there already.
2. Give it a name. Everything else has a good value. You can change it.
3. Click "Start".

![The page of a new run](how-to/pictures/new-run.png)

It takes a minute or two until it thinks. Then you see its thoughts in "Live
view".

After the first start, prompt, model, context size, its own computer, "Sees
messages", "Sees its context count" and "Can end a context early" stay as they
are. Want something else? Click "Copy" on the page of the
run. That makes a new run with the same settings, and you can change them there.

## How do I write to it?

In "Live view", type in the box at the bottom and press Enter. Shift and Enter
makes a new line.

![Live view with a message that waits](how-to/pictures/live-view.png)

Your message waits above the box until the AI gets it. Until then you can click
"Edit" or "Remove". "Send now" cuts in at once. It is there only when messages
come "From the start". The AI may decide not to answer.

What it knows of messages is your choice, before the first start. "Sees messages"
has "From the start", "After my first" and "Never".

- **The line at the left says what it is.** Purple: it thinks, or changes its notes.
  White (black on the light page): said to itself. Blue: what it did. Green: what came back. Teal: a message
  to you. Orange: its journal. Grey: from the program. Red: a step that went wrong.
- **Wider text:** "Settings", "Appearance", "Text width".
- **Only the messages:** click the filter button beside "Screen", then "Messages
  only".
- **Commands:** type / in the box. You see a list, such as /stop and /save. The AI
  never sees a command.

## How do I send it a file, or get one back?

Click "+" beside the box and choose "Files", "Photos" or "Folder". Any kind of file
goes, up to 2 GB each. You can also drop files on the page. The run needs its own
computer for that. Without one, only text and pictures go.

Your files go into its computer first, then your message follows. If they cannot go
in just now, the program tries again every minute.

![Files from the AI, below its message](how-to/pictures/files.png)

A file from the AI stands below its message. Click "Save" to keep it. Be careful
with programs: the AI may have made them, or found them on the internet.

## How do I dictate?

1. Press the microphone beside the box and speak.
2. Press it again. Your words appear in the box.
3. Read them, correct them and send them.

There is no speech model at first. The microphone then opens "Settings",
"Dictation". Choose one there and click "Add...".

What you say is turned into text on your PC. The sound goes nowhere else and is not
kept. If you leave the page while you speak, dictation ends there.

Rare names can come out wrong. Very short sounds may not be understood, so say a
whole sentence. Set your language in "Settings", "Dictation". You can also delete
the speech model there.

## How do I stop it, and how do I quit?

![The question after Stop](how-to/pictures/stop.png)

- **Stop** at the top ends the run and saves it. "Start" goes on from there.
- **Only stop thinking** leaves its computer on.
- **Emergency stop** is for when something is wrong. It ends **all** runs on this
  PC at once and cuts their internet. What was not saved can be lost.
- **Quit** is in "Settings", "Application", and in the menu of the icon beside the
  clock. A run that works is stopped and saved first.

When nothing works, closing the window ends the program. When a run works, it asks.

Does the window not answer? Open the Windows Start menu, type "Emergency stop" and
click it. A black window with text is meant to be so.

## How do I save, and go back?

In "Live view", click the disk symbol at the top right ("Save checkpoint"). The run
may be working. It holds still for a moment and is told nothing.

To go back, stop the run first. Open its page in "Run Management", click
"Checkpoints", then "Load" beside one.

![The question before a checkpoint is loaded](how-to/pictures/load-checkpoint.png)

- A checkpoint holds its mind, its messages and the disk of its computer.
- The run is saved as it is now before it goes back. So you can always return.
- Programs that were open in its computer are closed afterwards.
- What it did on the internet stays done.

"Automatic checkpoints" on the page of the run saves by itself, as often as you
choose. It is off at first.

A **backup** is something else. The program makes one every day, for when a drive
breaks. It is safer on another drive: "Settings", "Storage folder".

**Deleting:** "Move to Trash" on the page of a run. It stays there for 7 days. Then
it is gone for good.

## How do I use another model?

Click "Run Management", "Models".

- One of the list: click "Add..." beside it.
- A file of your own (.gguf or .strata): click "Add your own model". Your file stays
  where it is. Move or delete it, and the model leaves the list. Put it back, and the
  model is there again.
- "Delete" beside a model the program loaded deletes its files.

![What is downloaded before a model is added](how-to/pictures/add-a-model.png)

The program picks the engine and tests the model once. That waits until no run
works. Then make a new run and choose the model there. A run that was started keeps
its model.

The program says when a model is slow or too big for your PC. That is advice. You
can add it anyway.

## How much memory does it use?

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

"Health", "PC load" shows what is in use now.

## How do I use it from my phone or another computer?

1. Put Tailscale on this PC and on the other device, with the same account. It is
   another company's program, free for personal use: https://tailscale.com
2. On the PC, click "Settings", "Devices" and switch remote access on.
3. Open the address that stands there on the other device.
4. The PC asks whether it may connect. Click "Allow".

![Your devices](how-to/pictures/devices.png)

A device you allow can do everything you can do at the PC. Lost one? Click "Remove"
on the same page. The PC has to be on, with the program open.

Notifications on an iPhone need the page as an app: open it in Safari, tap
"Share", then "Add to Home Screen".

## Is it safe, and what can it reach?

With its own computer the AI works apart from your files. It can use the internet
by itself, through your connection. "History", "Websites" shows where it was.

"Internet" on the page of the run switches that off, at any time. Its computer,
your messages and your files still work.

It can be wrong, and it can write things that are not true. Without its own
computer it can only remember things and write to you.

Everything stays on this PC. If you use an engine or a server of your own, that one
receives all that the AI reads and writes.

## It does not start, or setup stopped

The page says what is wrong and has a button for it. What helps most often:

- **"Another program uses the memory or the graphics card"**: close games and other
  AI programs, then click "Try again".
- **A file is missing, or your own engine was updated**: stop the run and open
  "Repair" in "Settings", "Application".
- **A virus scanner takes a part away**: look in its list, then click "Try again".
- **The internet broke off**: click "Try again". What is loaded stays.
- **The program stopped a run by itself**: "Health", "Alerts" says why. Allow it to
  start again there.
- **The program does not answer**: wait a minute. Then quit it with its icon beside
  the clock and open it again.

**It is slow?** Close other programs, most of all games. "Health", "PC load" shows
what is full. A smaller model is faster, and so is a smaller context size in a new
run.

## How do I update or remove it?

The program does not look for new versions by itself. Click "Settings",
"Application", then "Open the page" beside "New versions". Is there a newer one?
Download its installer and open it. A run that works is stopped and saved first.
Your runs, models and settings stay.

To remove it, open Windows Settings, "Apps", "Installed apps" and choose
"Uninstall". Your runs and models stay, unless you tick that they are deleted too.
That cannot be undone.

## Where do I ask?

Write what you did and what you saw at
https://github.com/bricehoehn/persistence-harness/issues. Everyone can read it, so
leave out private things.

**A security fault:** report it privately. Open
https://github.com/bricehoehn/persistence-harness, click "Security", then "Report a
vulnerability". Is that button not there? Then open an issue that says only that you
found a security fault, and ask for a private way. Never put details of it into a
public issue.
