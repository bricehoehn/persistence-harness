# Persistence Harness: how to

You only need **part 1**. Every other part stands alone: read it when you want it.
Once the program runs, this text is also under "Help" in its window.

Not everything here has been tried on a real
PC: see [Not tried yet](#10-not-tried-yet). On your PC, names and numbers can
differ from the pictures.

1. [Get it running](#1-get-it-running)
2. [Talk to it and watch it](#2-talk-to-it-and-watch-it)
3. [Stop it](#3-stop-it)
4. [Its own computer](#4-its-own-computer)
5. [Phone or another computer](#5-phone-or-another-computer)
6. [A different model](#6-a-different-model)
7. [Save, go back, several runs](#7-save-go-back-several-runs)
8. [Something is not working](#8-something-is-not-working)
9. [Update it or remove it](#9-update-it-or-remove-it)
10. [Not tried yet](#10-not-tried-yet)

## Words used here

- **Model:** the AI itself. It is one very large file.
- **Engine:** the program that makes the model work.
- **Run:** one life of the AI: what it remembers and what it did.
- **Tools:** what the AI uses to do things, such as writing to you or running a
  program.
- **Server:** a program that waits and answers other programs. An address that
  starts with http://127.0.0.1 means a server on this PC.
- **Backup:** a second copy, kept in case the first one is lost.
- **The AI's own computer:** a pretend computer inside your PC. It is also called
  a virtual machine, or just "machine".
- **Memory of your PC:** the part your PC thinks with, counted in GB. It is not
  the same as disk space.
- **Memory of the AI:** what the AI keeps and can look up later.
- **Graphics card:** the part of a PC that draws the picture. It also does most of
  the AI's sums.
- **GB:** a size. A film is a few GB.
- **Download:** to copy something from the internet to your PC.
- **Web browser:** the program you look at websites with.
- **Installer:** the program that puts another program on your PC.
- **Administrator:** the person, or the password, allowed to change Windows itself.
- **Virus scanner:** a program that guards your PC and may remove files.

## What it is

A program that runs an AI on your own PC. The AI keeps a memory. It can write to
you, and if you let it, it can use its own computer and the internet by itself.
It can be wrong. You can watch it and stop it at any time.

## What your PC needs

- Windows 11.
- 80 GB of free disk space.
- Best: 48 GB of memory and an NVIDIA graphics card with 12 GB. With less it may
  be slow or not work.
- The internet for setting up. About 30 to 40 GB is downloaded. Setup shows the
  exact size before it starts.

## 1. Get it running

### Install the program

If somebody already gave you the "setup.exe" file, start at step 3.

1. Open https://github.com/bricehoehn/persistence-harness/releases in your web
   browser.
   You see: the list of versions, the newest at the top.
2. Click the file whose name ends in "setup.exe".
   You see: your browser downloads it.
3. Double-click the downloaded file.
   You see: "Welcome to the Persistence Harness Setup Wizard". Windows may first
   show a blue box "Windows protected your PC". Then see part 8.
4. Click "Next".
   You see: "License Agreement". This is the licence, the rules for using the
   program.
5. Click "I accept the agreement".
   You see: a dot beside it.
6. Click "Next".
   You see: two boxes to tick. "Put an icon on the desktop" is already ticked.
7. Click "Next".
   You see: "Ready to Install".
8. Click "Install".
   You see: a bar that fills, then a last page.
9. Click "Finish". "Open Persistence Harness" is already ticked.
   You see: the program's window with "Step 1 of 11".

The installer's pages, for steps 3, 5, 6 and 7:

![The installer's first page](how-to/pictures/install-1-welcome.png)

![The licence, with "I accept the agreement" chosen](how-to/pictures/install-2-licence.png)

![The two boxes to tick](how-to/pictures/install-3-icons.png)

!["Ready to Install"](how-to/pictures/install-4-ready.png)

### Set it up

The program shows eleven steps. You can close the window at any time: setup goes
on where it was. There is a "Help" button at the top of every step.

### Step 1 of 11: Welcome

1. Click "I have read the terms and I agree". Read the four texts first if you
   wish.
   You see: a tick.
2. Click "Continue".
   You see: "Your PC".

![Step 1: Welcome](how-to/pictures/setup-01-welcome.png)

### Step 2 of 11: Your PC

1. Click "Continue".
   You see: "Where should the big files go?" The page before says whether your PC
   is as recommended. If it may be slow or not fit, you can still go on.

![Step 2: Your PC](how-to/pictures/setup-02-your-pc.png)

### Step 3 of 11: Where to put it

1. Click "Continue". The folder is already filled in.
   You see: "Choose the engine".

To use another drive, click "Choose folder" before "Continue". Pick a drive inside
your PC, and use only plain English letters in the folder name.

![Step 3: Where to put it](how-to/pictures/setup-03-folder.png)

### Step 4 of 11: The engine

1. Click "Continue". The right engine is already picked.
   You see: "Choose the AI model".

On a PC with a fitting NVIDIA card (12 GB or more) and enough memory, the engine
picked is Strata. On other PCs it is llama.cpp. Your page can look different from the
picture.

![Step 4: The engine](how-to/pictures/setup-04-engine.png)

### Step 5 of 11: The AI model

1. Click "Continue". The right model is already picked.
   You see: "Give the AI its own computer?"

With Strata the models are called "Compact" and "Larger". With llama.cpp they are
"Recommended", "Smaller" and "Smallest".

![Step 5: The AI model](how-to/pictures/setup-05-model.png)

### Step 6 of 11: The AI's own computer

1. Click "Continue". "Yes, set it up" is already picked.
   You see: "Speed settings".

If you only want to chat with it, click "No, not now" before "Continue".

![Step 6: The AI's own computer](how-to/pictures/setup-06-computer.png)

### Step 7 of 11: Speed settings

1. Click "Continue".
   You see: "Check, then install", with a list of everything to be downloaded.

![Step 7: Speed settings](how-to/pictures/setup-07-speed.png)

### Step 8 of 11: Download and install

1. Click "Download and install". The button is at the bottom of the list.
   You see: "Installing", with bars. This can take hours.

On the PC these pictures were taken on, the model was already there. So the
picture says 6.6 GB. For you it is much more: the page shows the size.

![Step 8: Download and install](how-to/pictures/setup-08-download.png)

With Strata, the model is also made ready once while it installs. The list says
so, and you see "Making the model ready for Strata, once". It needs about 6.5 GB
more space.

While it installs, this can happen:

| What you see | What to do |
|---|---|
| "Windows needs your OK" | Click "Ask Windows now", then "Yes" in the Windows box. It adds a second wall around the AI's computer. If you cannot, click "Skip this": setup goes on. |
| "Something went wrong" and a button "Use llama.cpp instead" | Strata did not work on this PC. Click that button, pick a model, and go on to "Download and install" again. |
| "Restart your PC" | Restart it, sign in and open Persistence Harness. Setup goes on by itself. |
| You want to stop for now | Click "Pause". Later click "Go on". What was downloaded is kept. |

1. Wait for "Everything is installed".
   You see: "A few short questions are left."
2. Click "Continue".
   You see: "Your choices".

### Step 9 of 11: Your choices

1. Click "Continue". You can change these later in Settings.
   You see: "Use it from your phone?"

![Step 9: Your choices](how-to/pictures/setup-09-choices.png)

### Step 10 of 11: Your phone

1. Click "Continue".
   You see: "Your first run".

![Step 10: Your phone](how-to/pictures/setup-10-phone.png)

### Step 11 of 11: Your first run

1. Click "Finish setup". The button is at the bottom of the page.
   You see: "Almost done", then the main page.

You may first give the run a name, or change the first words the AI reads. The
words cannot be changed after the first start.

"Communication" is on "After the first message": the AI does not know that you can
write to it until you do. With "From the start" it knows at once. This cannot be
changed after the first start either.

![Step 11: Your first run](how-to/pictures/setup-11-first-run.png)

### Start it

![The main page, ready to start](how-to/pictures/main-ready.png)

1. Click "Start" at the top right.
   You see: the question "Start this run on the PC?"
2. Click "Confirm start".
   You see: "Starting..." in the bar. The line at the top may still say "Ready to
   start" while the AI's own computer comes up. Then it says "Thinking", and
   words appear in the middle of the page. That is what the AI is thinking and
   doing.

It is running. You can stop reading here.

## 2. Talk to it and watch it

### Write to it

1. Click in the box at the bottom, "Write to the model".
   You see: a cursor in the box.
2. Type your message.
   You see: your words in the box.
3. Press Enter.
   You see: "Sent". The model reads it when it looks. That can take a while, and
   it may not answer.
4. Click "Messages" at the top.
   You see: your messages and the model's. "Read" means it has seen yours.

To add a file or a picture, click the paper clip left of the box.

![Messages, with an answer from the model](how-to/pictures/messages.png)

### Watch it

1. Click "Stream".
   You see: its thoughts and actions, newest at the bottom.
2. Click "Screen".
   You see: the screen of the AI's own computer.
3. Click the small button at the top left (a square with a line at its side).
   You see: a list with more pages, for example "Status", "Notes" and "Journal".
   If the list was already there, it closes: click again.

Closing the window does not stop the AI. A small icon stays beside the clock.
Click it to open the window again.

## 3. Stop it

### The normal stop

1. Click "Stop" at the top right.
   You see: two choices.
2. Click "Stop everything".
   You see: what it is doing, then "Run stopped". "Start" can be clicked again.

![The question after "Stop"](how-to/pictures/stop.png)

"Stop model" stops only the AI and leaves its own computer on. "Stop everything"
stops both. Work that was not saved inside its computer may be lost.

### The emergency stop

Use this when something is wrong or the normal stop does not work.

**The emergency stop ends ALL runs that are working on this PC**, not only the one
you see, also those of another copy of the program. It cuts their internet and
freezes their computers. Work that was not saved may be lost. It may miss a run
that another copy is only just starting, so look at that copy too.

1. Click "Emergency stop" at the top right.
   You see: a question.
2. Click "Stop all now".
   You see: "Emergency stop done. The check found everything stopped." The red
   box stays until you close it.

If the window does not work, do this instead:

1. Open the Windows Start menu.
   You see: a box to search in.
2. Type "Emergency stop".
   You see: "Persistence Harness - Emergency stop".
3. Click it.
   You see: a black window with text. That is meant to be so.
4. Wait until it says what happened.
   You see: a result. If it says it is not sure, restart your PC.

You can also right-click the icon beside the clock and click "Emergency stop
(all runs on this PC)".

For about a minute the page may still say "VM status: unconfirmed" ("VM" is the
AI's own computer). A reply that was being written is marked "broken off, not
kept".

To go on afterwards, click "Start". It says that an emergency stop is in effect
and asks first. It ends the emergency stop for this run only.

### Stop from the icon

1. Right-click the icon beside the clock.
   You see: a menu.
2. Click "Stop the run".
   You see: the run stops. It does not ask first.

### Close the whole program

1. Right-click the icon beside the clock.
   You see: a menu.
2. Click "Quit".
   You see: the program ends. If a run is working, it first asks: click "Stop the
   run and quit".

## 4. Its own computer

With its own computer the AI can run programs and use a web browser, away from
your files. What it sends to the internet goes through your connection.

### See what it does

1. Click "Screen" on the main page.
   You see: the desktop of the AI's computer.
2. Click "Connections" in the list on the left (see "Watch it" in part 2).
   You see: which websites it reached, and when.

The AI's computer gets your PC's time zone when it is built, and keeps it. If
you later move the PC to another time zone, its clock still shows the old one.
A computer built by an earlier version of the program shows UTC, the world's
standard time, instead. The times on the page follow your PC in both cases.

To give a run more memory or processors, click "Settings", then "Environment",
before the run's first start.

### Add the computer later

If you said "No, not now" in setup, you can still add it.

1. Stop the run with "Stop everything" (part 3).
   You see: it stops.
2. Click "Settings".
   You see: a list of settings.
3. Under "Application", click "Add or repair".
   You see: a question.
4. It says that this takes the place of the page until you come back, and that
   the run and its computer have to be stopped. Click "Open".
   You see: the setup page, with "Add or change something" and "Repair what is
   missing". If it says something still works,
   stop the run and its computer first.
5. Click "Add or change something".
   You see: the choices. Choose the AI's own computer and follow the pages.
   Nothing is downloaded before you agree to the list.
6. Click "Back to your runs" when it is done.
   You see: your run again.
7. Make a new run (part 7) and choose "With a machine".
   You see: a run with its own computer. Runs made before do not get one.

## 5. Phone or another computer

This uses Tailscale. Tailscale is another company's app (free for private use)
that joins your own devices privately. This part has not been tried with a real
phone.

### Switch it on, at the PC

1. Get Tailscale from https://tailscale.com and install it.
   You see: a Tailscale icon beside the clock.
2. Sign in to Tailscale.
   You see: it says it is connected.
3. Put the Tailscale app on your phone and sign in with the same account.
   You see: your PC in its list.
4. In Persistence Harness, click "Settings", then "Remote Access".
   You see: an address starting with "https", and lines below it. Read them: your
   PC's Tailscale name goes into a public list.
5. Click "Switch on".
   You see: "Remote access is on". Tailscale may first ask you to agree on its
   website. Windows may ask you to run a line as administrator.
6. Click "Test".
   You see: "The address works as far as this PC can tell."

### Add the phone

1. Under "Devices", choose what the phone may do: "Can do what you can, except
   what only this PC may" or "Only looks".
   You see: your choice.
2. Click "Add a device".
   You see: a square code picture and a code of 8 letters and numbers. The code
   works once, for 10 minutes.
3. Point the phone's camera at the square picture and open the link.
   You see: "Add this device" with the code filled in.
4. Type a name for the phone and tap "Add".
   You see: the page of your run.

To get an icon like an app, open "Settings" on the phone and do what "App on this
device" says. On an iPhone or iPad that icon needs its own code. An app added
earlier keeps its old icon until you remove it and add it again.

To take access away, click "Remove" beside the device on your PC. To switch it all
off, click "Switch off".

A phone that may do what you can also has "Emergency stop". It ends all runs on
the PC. The PC must be on, awake and signed in, with the program open.

## 6. A different model

Most people never need this. The program has been used with the Qwen4-35B models.
Other models have not been tried.

The program that makes a model work is the engine. There are three ways to get
one: see "The engine" at the end of this part.

### While setting up

Your own model file (a .gguf file) works with llama.cpp, not with Strata. If
Strata is picked, first choose llama.cpp in setup step 4: "Set one up for me",
then "llama.cpp".

1. In setup step 5, click "I already have a model file".
   You see: a box "Model file".
2. Type where the file is, for example D:\Models\name.gguf.
   You see: your words in the box.
3. Click "Continue".
   You see: the next step.

The file is tested while it is installed. At the end of installing you see "Your
model file works, with these limits:" and a list. If the model cannot use tools,
you see "Your model file does not work with this program." and what was found.

### After setup

![The question before "Add or repair"](how-to/pictures/add-or-repair.png)

1. Stop the run with "Stop everything" (part 3).
   You see: it stops.
2. Click "Settings".
   You see: a list of settings.
3. Under "Application", click "Add or repair".
   You see: a question.
4. It says that this takes the place of the page until you come back, and that
   the run and its computer have to be stopped. Click "Open".
   You see: the setup page, with "Add or change something" and "Repair what is
   missing".
5. Click "Add or change something".
   You see: the choices. Choose the model, follow the pages and agree to the list.
6. Click "Back to your runs" when it is done.
   You see: your run again. It keeps its old model.
7. Make a new run (part 7) and choose the new model in it.
   You see: a run that uses the new model. The old models stay too.

### The engine

In setup step 4, "Choose the engine", there are three ways. Not sure? Leave the
first one and click "Continue".

### The engine: set one up for me

1. Leave "Set one up for me" chosen. Under it, the engine for your PC says
   "Picked for your PC". Click "Continue".
   You see: the next step. You type nothing. It is downloaded only after you agree
   to the list in step 8.

There are two engines here:

- **Strata** is proposed on a fitting NVIDIA card with 12 GB or more, when the
  graphics driver is new enough and the PC has enough memory. The engine and model
  are about 28 GB to download. The model is made ready once. Strata has been tried
  on one PC with a 12 GB NVIDIA card. How fast it is on your PC is not known
  before it runs there.
- **llama.cpp** is used on other PCs, and you can choose it yourself. It also
  takes your own model file.

### The engine: it already runs

Use this for a model server that you start and end yourself, for example Ollama
or LM Studio. It must be on this PC. It gets everything the AI reads and writes.

1. Click "It already runs".
   You see: boxes to fill in. "Fill in the address of" offers examples.
2. Type the address in "Address of your server", for example
   http://127.0.0.1:8080.
   You see: your words in the box.
3. Check "Context size": how much the AI can keep in view. It must be at least
   32768. Tick "The model can look at pictures" only if it can. Type a key only
   if your server asks for one.
   You see: your choices.
4. Click "Test".
   You see: a list of what was tested. If you are asked to pick a model under
   "Model name", pick it and click "Test" again.
5. Click "Continue".
   You see: the next step.

A stop in this program ends only its own questions to your server. The server
goes on until you stop it in its own program.

### The engine: start my own engine program

Use this for an engine on this PC that should start and end together with your
run. It gets everything the AI reads and writes, and it runs with your rights.

1. Click "Start my own engine program".
   You see: boxes to fill in. "Fill in the start line of" offers examples. "(not
   tried)" means nobody has run this program with that engine yet.
2. Fill in "Program file": one .exe file on this PC.
   You see: your words in the box.
3. Fill in "Start line", one word or value in each line. Write {port}, {model}
   and {context} where those belong.
   You see: your lines in the box.
4. Check "Address it answers at", like http://127.0.0.1:8099. "Model file",
   "Working folder" and "Model name" may stay empty. "Context size" must be at
   least 32768.
   You see: your words in the boxes.
5. Click "Show what will be started".
   You see: the whole line, the folder and a fingerprint of the file (a long code
   that changes when the file changes).
6. Read it. If it is right, click "Start it once and test".
   You see: a list of what was tested. This can take many minutes on a PC without
   a graphics card.
7. Click "Continue".
   You see: the next step.

The program starts your engine with a run and ends it with the run, with all it
started. A new test also counts for runs you made earlier with the same start
line.

If the engine program or your own model file changes, for example by an update,
the run does not start and says so. Your run is kept. Click "Settings", then
under "Application" click "Add or repair". For your own engine program, go to the
engine, look at the start line and click "Start it once and test". For your own
model file, choose it again and install.

### What the test says

It looks at: tool calls, thinking, pictures (if ticked), context size, counting,
stopping a reply, text from outside and saved state. Each says "Works", "Works,
with a limit" or "Does not work". A model that cannot call tools cannot be used.

A key is kept in Windows' protected storage and is not shown again. You can set
up an engine only at this PC, never from a phone.

To change the engine after setup, stop the run and its computer. Click
"Settings", then under "Application" click "Add or repair". A new run picks from
the models set up there.

## 7. Save, go back, several runs

### Save where you are

A saved point is called a checkpoint. A run can be saved only after it has been
started once and then stopped.

1. Stop the run with "Stop everything" (part 3).
   You see: it stops.
2. Click "Settings", then "Save checkpoint".
   You see: a box "Checkpoint name".
3. Type a name.
   You see: your words in the box.
4. Click "Save checkpoint".
   You see: "Checkpoint saved." and your name in the list.

### Go back

This works for a run **without** its own computer. For a run with one, the page
cannot go back.

1. Click "Settings", then "Save checkpoint".
   You see: your saved points.
2. Click "Restore and switch" beside one.
   You see: a new run from that point. Nothing starts by itself.

It goes on with the engine that is set up now, and reads its context again. If
its model is not set up on this PC any more, the page says so; add it with "Add or
repair" first (part 6).

Going back does not undo what the AI already did on the internet.

### Backups

The program also makes a backup of each run once a day while it works. A backup
holds the run's whole history, the AI's memory files and your bookmarks. It does
**not** hold the files on the AI's own computer, pictures, messages still waiting,
or saved points.

Without a folder of your own, backups stay beside the run, on the same drive. If
that drive breaks, both are gone. To use another drive:

1. Click "Settings", then "Storage". Do this at the PC itself.
   You see: "Where backups go".
2. Type a folder in "Folder for the backups of new runs", for example E:\Backups,
   and click "Save".
   You see: "Saved."
3. A run you already have keeps its old place. To move it, stop it, click "Use
   the folder for new runs" beside it, then "Use it".
   You see: the new folder beside the run. Older backups stay where they were.

Each run's backup folder is closed to other users of the PC. A drive formatted as
FAT or exFAT cannot do that; the page says so and asks first.

If the drive is away or full, the run goes on and you get an alert. The program
tries again every half hour while the run works.

### Bring back a lost run

If a run's folder is gone, "Storage" lists it under "Runs found only in the
backups". After installing again, first choose the same backup folder as before.

1. Stop the AI's own computer too, with "Stop everything" (part 3).
   You see: it stops.
2. Click "Bring back" beside the run.
   You see: a question.
3. Click "Bring back".
   You see: the run in your list of runs. It is not started.

What the AI did after that backup is lost. From a backup a run comes back with its
archive and its memory. A run with its own computer gets a new, clean one: every
other file and program on the old one is lost, and the AI is told so.

It goes on with the engine that is set up now, and reads its context again (what
it had in view). Its model has to be set up on this PC. If it is not, add it with
"Add or repair" first (part 6).

After a new installation of Windows the backup folders may not open. "Settings",
"Storage" then names them and shows the line to run in PowerShell as
administrator, which opens them.

### Make another run

![The list of runs, "Run Library"](how-to/pictures/run-list.png)

Only one run works at a time. A draft is a run you are still filling in.

1. Stop the run with "Stop everything" (part 3).
   You see: it stops.
2. Click "Settings", "Run Management", then "New draft".
   You see: a form.
3. Fill in a name, and choose "With a machine" or "Without".
   You see: your choices. You can leave the other boxes. "After the first message"
   under "Communication" needs a machine.
4. Click "Save draft".
   You see: the draft saved.
5. Click "Prepare run".
   You see: a question.
6. Click "Create folder".
   You see: "The new run has not started."
7. Click "Run Library".
   You see: your runs.
8. Click "Switch" beside the new run.
   You see: a question.
9. Click "Archive and switch". It may say "Discard and switch".
   You see: the new run's page. Click "Start" when ready.

Going back to the old run is the same: "Run Library", then "Switch". If a message
says another run's computer is still on, click "Shut down its machine".

## 8. Something is not working

| What you see | What to do |
|---|---|
| "Windows protected your PC" | Only if the file came from the address in part 1: click "More info", then "Run anyway". |
| Setup says Windows would block parts (Smart App Control) | This PC cannot run it as it is. Do not switch protection off. Ask the grown-up who looks after the PC. |
| "Something went wrong" while installing | Read the two lines. Click "Try again". What was downloaded is kept. |
| "Another program uses the memory or the graphics card now" | Close games and other AI programs. Click "Try again". |
| "Starting..." for a long time, or "Start failed" | Wait a few minutes. Then click "Start" again. If nothing changes, quit the program (part 3) and open it again. |
| "The program does not answer" | Wait a minute. Then quit the program and open it again. |
| "This window needs WebView2" | WebView2 is a part of Windows that shows pages. Click "Open in the browser" in the icon's menu. |
| The model is very slow | Close other programs. A smaller model needs less. |
| "A part of the program disappears after unpacking" | A virus scanner may be taking it away. Look in the scanner's list, then click "Try again". |
| A part is gone after setup | Stop the run with "Stop everything". Click "Settings", "Add or repair", "Repair what is missing". If it shows a list, click "Download and install". If the page names a file, do what it says. |
| "Quit" says a program with administrator rights is in the way | It gives the program's name and number. Close that program, or restart the PC. |
| "Stopped by the harness" | See "Stopped by the harness" below. |
| You want to stop it now | Part 3, emergency stop. |

### Stopped by the harness

Sometimes the program stops a run itself because something is wrong. ("Harness"
is the program around the AI.) "Start" then does not work.

1. Click "Alerts" in the list on the left.
   You see: why it stopped, and since when.
2. Read the newest alert and deal with the cause.
   You see: the cause is gone.
3. Click "Allow this run to start again".
   You see: a question.
4. Answer the question.
   You see: the listed alerts are cleared. Nothing has started yet.
5. Click "Start".
   You see: the run starts.

The button is refused while the run or a stop of it is still working, during an
emergency stop, or if the run's saved history is damaged. The words beside the
button say which. You have the button at the PC and on a device that may do what
you can. A device that only looks does not have it.

Still stuck? Go to https://github.com/bricehoehn/persistence-harness/issues and
write what you did and what you saw. Everyone can read it, so leave out private
things.

**A security fault:** report it privately. Open
https://github.com/bricehoehn/persistence-harness, click "Security", then "Report
a vulnerability". If that button is not there, open an issue that says only that
you found a security fault, and ask for a private way to send the details. Never
put details of a security hole, or private data, into a public issue.

## 9. Update it or remove it

### Update

Updates from inside the program are switched off for now. Do this:

1. Download the new "setup.exe" as in part 1.
   You see: the file in your downloads.
2. Double-click it.
   You see: the installer. It closes the program by itself. If a run is working,
   it stops it properly first.
3. Click "Next", "Install", then "Finish".
   You see: the new version. Your runs stay.

### Remove

1. Open Windows Settings, "Apps", "Installed apps".
   You see: a list of programs.
2. Click the three dots beside Persistence Harness, then "Uninstall".
   You see: a box that lists where your runs and models are.
3. Click "Uninstall".
   You see: the program is removed. Your runs and models stay.

To delete your runs and models too, tick "Delete my runs, models and machine too"
before step 3, and click "Yes" when it asks again. Deleting cannot be undone.

## 10. Not tried yet

Nobody has seen these yet:

- the firewall rules (part of the second wall around the AI's computer),
  because the question for an administrator was skipped;
- using it from a phone or another computer ("Remote Access");
- the words in the small result window after an emergency stop from the icon;
- a PC that differs from the one it was tried on: no NVIDIA card, an AMD or Intel
  card, less memory, no WebView2, no way to run a pretend computer, another Windows user, or
  Windows 10;
- downloading the big model file (34 GB); a file already on the PC was used;
- Windows' warning about an unknown publisher (the installer is not signed);
- a first message in a new run of the installed program with "After the first
  message";
- going back to a saved point in the installed program. It passed the automatic
  checks, but nobody has done it there;
- bringing back a run that had its own computer, and opening backups after a new
  installation of Windows;
- a run over many hours, restarting the PC with "Start with Windows" on, a full
  disk, or no internet during setup.
