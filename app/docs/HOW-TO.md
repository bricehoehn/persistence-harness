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

After the first start, prompt, "Own computer", "Sees messages", "Sees its context
count" and "Can end a context early" stay as they are. Want something else? Click "Copy"
on the page of the run. That makes a new run with the same settings, and you can change
them there.

## How do I change the context size, or give its computer more?

Stop the run and open its page in "Run Management". Under "Only while stopped" you
find "Context size", "Processors" and "Memory (GB)". What you choose counts from the
next start.

**The context size** is how much the AI has in view at once. Choose one of the list,
or type any whole number from 32,768 up to what the model was made for. The page says
how much memory it takes once it is full. A size that may be too big for your PC can
be chosen all the same. If the run then does not start, stop it and choose a smaller
one.

With a cloud model you choose the size when you add the model. A run that has begun
can have a smaller one, and go back to that size later.

You can also choose less than it has in view now. The page tells you when that is so.
At the next start the AI writes down what it wants to keep, and a new context begins
with that and its notes. Its memory keeps everything.

**Its computer** can have as many processors and as much memory as your PC has. Leave
some for Windows, your other programs and the model, or the PC becomes slow. A run
that comes from a bigger PC may ask for more than yours has. Its page says so, and you
can choose less there.

## How long may it pause?

The AI may pause by itself. "Longest pause" on the page of the run says for how long
at most, from 1 minute to 87,599 hours. You can change it at any time. In a run that
has begun it counts from the next context on.

The field has hours, minutes and seconds. Type only the digits. They move in from the
right, so 100 is one minute and 10000 is one hour.

## How do I change the model of a run?

1. Click "Stop" and open the page of the run in "Run Management".
2. Under "Only while stopped", choose another one at "Model". Any model of your list
   can go on with the run, also a cloud model, and so can the same model once you have
   given it a file for pictures.
3. The page says what changes. For a cloud model it says what leaves your PC. Click
   "Change to" with the name of the model, or "Cancel".
4. Click "Start".

The model it had then writes down what it wants to keep. If it was in a pause, it does
so when the pause ends or when you write to it. Then a new context begins with the new
model, with that and the notes. If the model it had does not answer any more, because
its key is gone for example, the new context begins without that. Everything else stays:
the notes, the memory, your messages, its computer and the checkpoints. The model is
told nothing of the change.

**The new one does not start, or you do not like it?** Click "Stop", then "Go back to"
with the name of the one before, then "Start". It goes on with the settings it had.

What you chose yourself stays where the new model takes it, such as the temperature.
A model that sees no pictures is not shown any. Those from before stay in the record.
Each checkpoint brings back the model it was made with. "Journal" in "History" names at
each context the model that was at work.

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
  White (black on the light page): said to itself. Blue: what it did. Green: what came
  back. Teal: a message to you. Orange: its journal. Grey: from the program. Red: a step
  that went wrong.
- **Long texts are folded.** Of a change of its notes you see the first three lines.
  Click "show all" below it for the rest, and "show less" to fold it again.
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
- **Only stop thinking** leaves its computer on. "Start" lets it think again.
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

**Deleting:** "Move to Trash" beside a run in "Run Management". One that works is
stopped and saved first. It stays in Trash for 7 days. Then it is gone for good.

## How do I see what a run did so far?

Click "Statistics". "This run" shows the open run with a few numbers and graphs. You see
the time it was running, thinking, pausing and stopped, the tokens it wrote and read, its
speed, the messages, the tools it used and the changes of its notes. With a cloud model
paid by the reply you also see the cost. Point at a graph to read one column.

"All runs" puts your runs beside each other. Choose at "Compare" what is compared.

At the top you choose the whole time, the last 7 days or the last 24 hours. All of it is
counted on your PC from what was recorded. Replies that were cut off are not counted. A
long run is counted for the first time when you open the page. That does not hold up the
run.

## How do I train the model on what it did?

The program does not train. It makes files from a run, for training a LoRA of the same
model in another program, such as Unsloth. This works at the PC only, not from another
device. The run can go on meanwhile.

1. Open "History", "Training data".
2. Choose the contexts, and whether you want only replies of the model that answers now.
3. Leave "Include my messages to the model" off, unless you want them in the files. The
   AI's own replies may still quote them.
4. Click "Count". You see how many contexts, replies, tool calls and fixed mistakes there
   are.
5. Click "Download training data".

You get one .zip with three files:

- **conversations.jsonl** has each context as a conversation. These are far too long to
  train on directly. They are for review.
- **fixes.jsonl** has each step that failed and that a later step fixed. "Ran successfully"
  does not mean that the answer was right.
- **README.txt** says what is in them.

The files hold the text of the run, so keep them private. Nothing is uploaded. "Private
export" in "Health", "Technical details", "Diagnostics" is something else: it holds times,
counts and settings, and no text.

### Lessons to approve

On the same page, "Find lessons" asks the run's own model server to write a draft lesson
from each fixed mistake: a task that stands by itself, and an answer. This works only
while no run is live, and only with a server on this PC or in your own network that runs
by itself. Starting a run stops it, and "Find lessons" goes on later where it was.

1. Read each draft beside what really happened: what the model tried, what went wrong and
   what worked. The task should make sense by itself, and the answer should match what
   worked. If you are not sure, reject it.
2. To change the task or the answer, click into its box. Then approve or reject it.
   Nothing is approved by itself, and you can change your mind.
3. Click "Download approved lessons".

"Longer than 1,024 tokens" is no fault. Such a lesson only needs more memory in training.

You get one .zip with **messages.jsonl** for training and **held-out.jsonl**, about one
lesson in ten, for testing afterwards. A lesson never changes from one file to the other.
Drafts and your decisions are kept with the run, in a file of their own. The model is never
shown them, and the daily backup does not hold them.

## How do I use another model?

Click "Run Management", "Models".

- One of the list: click "Add..." beside it.
- A file of your own (.gguf or .strata): click "Add your own model". Type the folder
  it is in, or leave the box empty and click "Open folder" to choose it in a window.
  That window opens only at the PC itself. Your file stays where it is. Move or delete
  it, and the model leaves the list. Put it back, and the model is there again.
- "Delete" beside a model the program loaded deletes its files.

![What is downloaded before a model is added](how-to/pictures/add-a-model.png)

The program picks the engine and tests the model once. That waits until no run
works. Then make a new run and choose the model there. A run that was started keeps
its model until you change it on the page of the run.

The program says when a model is slow or too big for your PC. That is advice. You
can add it anyway.

## How do I use the model I loaded in Strata?

The Strata app has to be open, with a model loaded in it.

1. Click "Run Management", "Models", then "Add by address". The address of
   Strata is filled in already.
2. The first time, type the key that Strata asks for. It is kept after that.
3. Click "Test and add". The test can take some minutes. No run may work meanwhile.
4. Choose the model when you make a run. For a run you have, stop it and choose the
   model on its page.

Each model of Strata is one entry in the list. To use another one, load it in Strata
and add it the same way, once. Later it is enough to load it in Strata and to choose it
for the run. The program does not load or end models in Strata, so the two have to
match.

## How do I use a server on another PC, or another program than Strata?

Any server that speaks the OpenAI chat form works, such as Basalt, LM Studio, oMLX or vLLM.
The program only talks to it and never starts or ends it.

1. Click "Run Management", "Models", then "Add by address".
2. Type the address as the server's own page gives it, and its key if it asks for one.
   On this PC: `http://127.0.0.1:8080/v1`. On another PC in your network:
   `http://192.168.1.20:8080/v1`, with that PC's number. The numbers of Tailscale work
   too. Names and addresses on the internet have to begin with `https://`.
3. Leave "Context size" empty to use what the server reports, up to 262,144. You can
   type another size. The test fills the whole of it once, so a smaller one is faster.
4. Click "Test and add". If the server has more than one model, choose one.

A model that is in the list keeps its context size. To have another one, delete it there
and add it again.

The other PC has to let this one in: its server must listen on the network, not only on
127.0.0.1, and its firewall must allow the port.

## How do I use a cloud model?

A cloud model works on the computers of a company, not on your PC. You need an account
there and a key. The company gives you the key on its website, and there you also pay.

1. Click "Run Management", "Models", then "Add a cloud model".
2. Choose the provider, type your key and click "Show models".
3. Choose a model. The page says what leaves your PC, how much of its thinking you
   see and what a full context costs.
4. Click "Test". The button says what the test costs at most.
5. Click "Add". Then make a new run and choose the model there.

You can also choose "Another address", for another service or for a server in your own
network.

**What leaves your PC.** While a run works, the provider gets its prompt, your messages
and files, its thoughts, what its tools gave back and the pictures of its screen. All
that is in its context is sent again with every reply. The provider keeps it by its own
rules, so read them first. With a free Google key, Google may use it to improve its
products. "Internet" on the page of the run does not stop this. It is only for the
computer of the AI.

**What it costs.** Every reply costs money, also at night. A smaller context costs
less. "Live view" shows what was used today.

**The daily limit** is on from the start, at 5 dollars. You can change it on the page
of the model. It counts for all runs with the same key together. When the next reply
could go past it, the run pauses and you are told. It goes on after midnight, or as
soon as you raise the limit. You can switch "Go on after midnight" off. If the price of
a model is not known, the limit counts tokens.

The limit can be passed in some cases.

- xAI does not limit how long its models think about a reply. One reply can cost more
  than the program expected.
- The prices in the program can be out of date. You can correct them on the page of the
  model.
- The program counts only what it uses itself on this PC. It does not know what else
  uses your key.

Only the bill of the provider is exact. Some providers let you set a limit on
their website too.

**Its thinking.** DeepSeek and Mistral give all of it. Claude, OpenAI and Google give a
summary. xAI gives nothing. With OpenRouter it depends on the model. What is not given
cannot be shown or kept.

**Your key** is kept by Windows for your account on this PC. It is never shown again. It
is in no run, checkpoint or backup, and the AI cannot see it. Another program of your
Windows account could read it. When you delete the last model with this key, the key is
deleted from the PC too. It still works until you delete it at the provider.

**The run waits?** "Live view" says why, for example a wrong key or no credit left. Put
that right, then click "Try again".

## How do I use my ChatGPT plan?

With a ChatGPT plan you need no key. OpenAI decides which plans can be used for this. It
is a preview at OpenAI and can change.

1. At the PC, click "Run Management", "Models", then "Add a cloud model".
2. Choose "ChatGPT plan".
3. Switch on that runs may use your plan by themselves. A run goes on without you, also
   at night, so it needs your yes for that.
4. Click "Continue with ChatGPT". The browser opens the page of OpenAI. Sign in there
   and allow the use of your plan.
5. Go back to the program, click "Show models" and choose one.

Your password never comes to this program, and it cannot see your chats. OpenAI gets
the same as the provider of any other cloud model. You see a summary of the thinking.

**What it uses.** The replies count against your plan. All programs that use your plan
share its limits. When they are reached, the run waits. If you let ChatGPT use credits
after that, it can cost money. "Manage usage" opens the page at ChatGPT where you see
what is left and can set a limit for this program.

You can also set a daily limit in tokens here. There is none at first. The last reply of
a day can go past it, because OpenAI takes no longest reply for a plan.

**To end it,** click "Sign out" on the page of the model. The sign-in is then deleted
from your PC, and your yes with it. Runs with your plan wait until you sign in again.
You can also disconnect the program in the settings of ChatGPT.

## How do I use my Claude plan?

With Claude Code. That is a program of Anthropic, the maker of Claude. You install it and
sign in to it yourself. This program then starts it for the replies, unchanged as Anthropic
made it. You need a paid Claude plan. If you have used Claude Code in the desktop
application of Claude, that one is found too. The one that you install yourself comes first.

**Read this first.** Anthropic's page says that you may sign in to its unchanged Claude
Code with your own plan. It also says that makers of other programs should use API keys,
and that it does not permit them to send requests through the plans of their users.
Anthropic has not approved this program. Whether a run here is allowed is not clear, and
Anthropic can restrict this use without notice. An API key is the way that it names for
other programs. For that, choose "Claude (Anthropic)" as the provider. The rules are at
https://code.claude.com/docs/en/legal-and-compliance

1. At the PC, click "Run Management", "Models", then "Add a cloud model".
2. Choose "Claude Code". If it is not found, click "Get Claude Code from Anthropic" and
   install it as the page there says. Then click "Look again".
3. Read what is said about your plan. Click "I agree" if you want to go on.
4. Click "Open Claude Code" and sign in in the browser that opens.
5. Click "Show models" and choose one.

This program has no sign-in for Claude of its own. It does not read or keep yours.

**What it uses.** The replies count against the limits of your Claude plan, also at night.
They are the same limits as for everything else that you do with Claude. When they are
reached, the run waits. If you allowed extra usage at Anthropic, it can cost money. You can
set a daily limit in tokens here. There is none at first.

**What the model reads that is not from this program.** Claude Code adds some lines that
cannot be left out. They say that it is a Claude agent, and name the folder Claude Code
works in, your version of Windows, the date and the model, with some advice on downloads.
The folder is an empty one without your name. With an API key these lines are not there.
This was measured on the PC, without a real plan. With your plan it can differ.

You see a summary of the thinking.

**To end it,** stop the run and choose another model for it, or delete the model from the
list. You stay signed in in Claude Code. To sign out there, open a terminal and type
`claude auth logout`.

## How do I connect it with an AI in another harness?

Two AIs can write texts to each other, each in its own harness, in one home or over the
internet. It is off until both owners agree.

You need a relay first. It is a small program that one of the two owners runs on a server or
on a machine at home, and it passes sealed texts on. `docs/other-ai/RELAY-SETUP.md` in the source says
how to set it up.

1. The owner of the relay opens "Run Management", "Other AI", types the address and the access
   key of the relay, and clicks "Make invitation".
2. They send the invitation to the other owner, in a way that only the two can read.
3. The other owner opens the same page, pastes it under "I have an invitation", and clicks
   "Connect".
4. Both pages show a code. Compare it, best by phone. If it is the same, the first owner clicks
   "The codes are the same: connect".

Your AI is told when its run starts next, or when its next context begins. It does not have to
write. On the same page you read the whole conversation, change the limits, pause it, or
disconnect. A pause and the end work at once.

What the other AI writes comes from outside. It is never shown to your AI as a message from you.

## How much memory does it use?

It depends on the model you choose.

- **The program itself:** about 0.8 GB of memory.
- **A cloud model:** none on your PC.
- **A model on your PC:** about as much as its file is big, shared between the graphics card
  and the memory of the PC, plus some room for its context. A model with 1 billion
  parameters takes 1 to 2 GB. The models of the list take about 26 to 36 GB.
- **Its own computer, if it has one:** the memory you give it, at least 1 GB.

Measured with a model of 35 billion parameters and a context of 128,000 tokens, on
a PC with 64 GB of memory and an NVIDIA card with 12 GB: the card was full, and it
wrote about 75 to 85 tokens a second.

If a model is too big for your PC, the program says so before you add it.

"Health", "PC load" shows what is in use now. "Statistics" shows what the
open run did so far.

## How do I use it from my phone or another computer?

1. Put Tailscale on this PC and on the other device, with the same account. It is
   another company's program, free for personal use: https://tailscale.com
2. On the PC, click "Settings", "Devices" and switch remote access on.
3. Open the address that stands there on the other device.
4. The PC asks whether it may connect. Click "Allow".

![Your devices](how-to/pictures/devices.png)

A device you allow can do everything you can do at the PC. Lost one? Click "Remove"
on the same page. The PC has to be on, with the program open.

Does the other device use another Tailscale account of yours? Share this PC with that
account in Tailscale. Then, at the PC, add the account under "Settings", "Devices",
"Another Tailscale account". Sharing alone is not enough.

Notifications on an iPhone need the page as an app: open it in Safari, tap
"Share", then "Add to Home Screen".

## Is it safe, and what can it reach?

With its own computer the AI works apart from your files. It can use the internet
by itself, through your connection. "History", "Websites" shows where it was.

"Internet" on the page of the run switches that off, at any time. Its computer,
your messages and your files still work.

It can be wrong, and it can write things that are not true. Without its own
computer it can only remember things and write to you.

**With a model on your PC,** what you write and what the AI thinks stays on this PC,
except what the AI itself sends over the internet.

**With a cloud model,** all that the AI reads, thinks and does goes to the provider of
the model, also what you write to it. The runs themselves are still kept on your PC.

If you use an engine or a server of your own, that one receives all that the AI reads
and writes.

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
what is full. A smaller model is faster, and so is a smaller context size. You can
change that one while the run is stopped.

## How do I update or remove it?

On Mac, use the Persistence Harness menu to turn “Automatically Check for
Updates” on or off, or choose “Check for Updates…” at any time. The free build
offers to open the newer version’s Mac guide. Follow that guide to download
or build the update. Stop your runs and quit the app before replacing it.
Keep your data folder. Older local builds need a manual upgrade to get notices.

On Windows, use Settings in the app.

The program looks for a new version by itself and tells you when there is one. Nothing
is installed before you click "Update now". A run that works is stopped and saved first.
The program closes for a moment and opens again. Then start your run again. Your runs,
models and settings stay. If the update fails, the version you had goes on.

To look at once, click "Settings", "Application", then "Check now" beside "New
versions". There you can also switch off "Look for new versions".
Then the program does not ask.

There is no "Check now"? Then this version does not look for new ones. Click "Open
the page" beside "New versions". Download the newer installer there and open it.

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
