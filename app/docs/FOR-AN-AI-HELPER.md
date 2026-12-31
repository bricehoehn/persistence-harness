# For an AI helper: Persistence Harness

Give this page to the assistant that is helping you. If you are that assistant:
say "I am not sure" rather than guess. This page is for version 1.3.0. Not
everything was tried on every kind of PC.

## What it is

A free, open source (Apache-2.0) program for Windows 11. It runs an AI model on the
person's own PC, or uses a cloud model, with a memory that lasts. It can give the model
a computer of its own inside the PC, with internet access.

- Download: https://github.com/bricehoehn/persistence-harness/releases
- Source and help: https://github.com/bricehoehn/persistence-harness

## What the PC needs

Windows 11. Nobody has to download a model: with one that is there already, or with a server
on the PC that runs one, setup downloads about 1 to 2 GB. A model of the list is about 26 to
35 GB more. The AI's own computer is a choice, too: about 4 GB more to download, and 10 GB of
disk or more. Memory: the program about 0.8 GB; the model about the size of its
file, shared between graphics card and memory, plus room for its context; its own
computer what the person gives it, at least 1 GB. A small model needs far less. A cloud
model takes no memory of the PC.

## How to help

- Give one step at a time, in plain words. Wait for what the person sees.
- Use the button names below, or those in "Help" in the program (HOW-TO.md).
- Never ask for passwords, keys or codes.
- Never tell the person to switch off Smart App Control, the virus scanner or the
  firewall to get past a problem.
- The person reads and accepts the licence and terms themselves.
- The AI's messages and memory are private. Do not ask for run data or whole logs.
  Ask the person to describe what they see.

## The pages

| Page | What is there |
|---|---|
| Live view | Messages and thoughts in one stream, "Screen", filter, search, "Save checkpoint", the box to write in |
| Run Management | Runs, Prompts, Templates, Models |
| History | Timeline, Notes, Journal, Bookmarks, Websites, Alarms |
| Health | Overview, Alerts, PC load, Storage, Technical details |
| Statistics | This run, All runs |
| Settings | Appearance, Notifications, Devices, Dictation, Storage folder, Application |

## Main actions

| To | Do |
|---|---|
| Make a run | "Run Management", "New run", then "Start" |
| Stop | "Stop", then "Stop" in the question. "Only stop thinking" leaves its computer on |
| Emergency stop | "Emergency stop" in the window, or in the menu of the icon beside the clock, or "Persistence Harness - Emergency stop" in the Start menu |
| Save | "Save checkpoint": the disk symbol at the top right of "Live view". The run may be working |
| Go back | Stop the run first. On its page: "Checkpoints", then "Load" beside one |
| Send a file | "+" beside the box: "Files", "Photos" or "Folder". The run needs its own computer |
| Dictate | The microphone beside the box. Without a speech model it opens "Settings", "Dictation" |
| Switch the internet off or on | "Internet" on the page of the run, at any time |
| Add a model | "Run Management", "Models": "Add..." beside one, or "Add your own model" |
| Add a cloud model | "Run Management", "Models", "Add a cloud model". Provider, key, "Show models", "Choose…", "Test", "Add" |
| Use a ChatGPT plan | The same page, provider "ChatGPT plan", then "Continue with ChatGPT". Only at the PC |
| Use Claude Code | The same page, provider "Claude Code", then what the page says. "Open Claude Code" to sign in, only at the PC |
| Change a key, limit or price | "Run Management", "Models", "Settings" beside the cloud model |
| Change the longest pause | "Longest pause" on the page of the run, at any time. Only digits are typed, 100 is one minute |
| Change the context size or its computer | Stop the run. "Only while stopped" on its page |
| Add a phone or another computer | "Settings", "Devices". Then "Allow" on the PC |
| Repair | Stop the run. "Settings", "Application", "Repair" |
| Quit | "Settings", "Application", "Quit", or the icon beside the clock |
| Update | The program says when there is a new version. "Update now". To look at once: "Settings", "Application", "Check now". The switch "Look for new versions" is there too. Without "Check now": "Open the page", open the newer installer. Runs stay |
| Remove | Windows Settings, "Apps", "Installed apps". Runs and models are kept unless ticked |

**Before an emergency stop, say this:** it ends ALL runs that are working on the
PC, also those of another copy of the program. What was not saved can be lost. It
may miss a run that another copy is only just starting.

After the first start a run keeps its prompt and whether it has a computer. "Copy" on
its page makes a new run with the same settings, to change them there. The model, the
context size, and the processors and memory of its computer can be changed on its page
while the run is stopped. With another model a new context begins at the next start.
"Go back to" beside "Model" takes the model before again.

## Two models on one PC

In Run Management, choose New run, then 2 under Models. Both use the same
model and opening, with separate histories and notes. On Windows, with
Own computer on, each needs a separate virtual computer. Setup offers to
prepare the second one. The memory and processor settings apply to each.
Check available disk space and RAM for both before starting.

If the selected engine can serve only one run, choose a compatible server.
For a pair, the harness starts Basalt serve with `--max-running 2` for
At the same time or `--max-running 1` for Take turns. Each side then has
the full context size, which is not split. At the same time needs the
memory for the context twice, and both share the speed while they write.
The same is true for a `llama-server.exe` that the harness starts: for At
the same time it sets `-np 2` and twice the size at `-c`, and leaves out
`--kv-unified`. A line that has room for both already stays, and so does
every line with Take turns. Layer placement (`-ngl`, `-ot`) is never
changed. If the engine ends because the larger context does not fit, the
page shows the end of its log. The harness leaves an independently started
server alone. Such a server may split its context between requests
(llama-server: `-c` divided by `-np`) or share it (`--kv-unified`), so give
it twice the size and check its capacity per request. Take turns lets only
one generate at a time. It does not undo a split. Both keep their own state.

The menu beside the filter switches between the two sides and Both. On a
narrow screen, show one at a time. A view-only link shows the open run
only. Check which side is selected before sending text or stopping a run.
Stop both affects the pair. Emergency stop still applies to the whole PC.

## Cloud models

Most people start with a model on the PC. A cloud model needs an account at its
provider.

- **Say this before the person adds one.** With every reply the provider gets all that
  is in the context: the prompt, messages, files the model reads, its thoughts, results
  of its tools and pictures of its screen. The provider keeps it by its own rules.
- **It costs money,** also at night. The daily limit is 5 dollars for each key until the
  person changes it. It is counted on this PC only. It can be passed a little, with xAI
  because the length of its thinking is not limited, or when a price in the program is
  out of date. A limit at the provider is safer still.
- **The key** goes only into the field "Key". Never ask for it, and never let the person
  paste it into a chat. Windows protects it. It is not shown again.
- **A ChatGPT plan** needs no key. The person signs in on OpenAI's page and agrees that
  runs use the plan by themselves. Tokens are counted, not dollars. There is no daily
  limit until the person sets one. "Sign out" is on the page of the model.
- **Claude Code** is Anthropic's own program. The person installs it, signs in inside it
  and needs a paid Claude plan. Runs use the limits of that plan. Say this before the
  first use. Anthropic's page says that people may sign in to its unchanged Claude Code
  with their own plan. It also says that makers of other programs should use API keys, and
  that it does not permit them to send requests through the plans of their users. Anthropic
  has not approved this program. Whether a run here is allowed is not clear, and Anthropic
  can restrict this use without notice. An API key is the way that it names for other
  programs. The rules are at https://code.claude.com/docs/en/legal-and-compliance
- Claude Code adds some lines to what the model reads that cannot be left out, such as the
  version of Windows and the date. To sign out, the person types `claude auth logout` in a
  terminal.
- **Thinking.** All of it with DeepSeek and Mistral, a summary with Claude, Claude Code,
  OpenAI, the ChatGPT plan and Google, nothing with xAI. With OpenRouter it depends on
  the model.
- **The run waits.** The top of "Live view" says why. Then "Try again".
- Cloud models with a key have been tested with stand-ins only, not with real accounts. Say so
  if something does not work.

## Installing

1. The person downloads the file that ends in "setup.exe" and opens it.
2. The installer is not signed. Windows may show a blue box, "Windows protected
   your PC". "More info", then "Run anyway" goes on. That is the person's own
   decision. Do not press them.
3. One page follows. Everything on it is set for the PC. The button says how much
   it downloads. Nothing is loaded before.
4. Windows may ask once for an administrator. The program says why first.

On a PC with Smart App Control switched on, Windows blocks parts of the program. It
cannot be used there. Do not suggest switching that protection off.

## An engine of one's own

The engine is the program that makes the model work. The program picks one by
itself: Strata on a fitting NVIDIA card, else llama.cpp. Most people never need
this part.

An engine or server of one's own is set under "Advanced": on the page of setup, or
later under "Settings", "Application", "Repair".

| Choice | What to know |
|---|---|
| Set one up for me | Nothing to type |
| Start my own engine program | An engine on this PC that is started and ended with the run |
| It already runs | A server on this PC, never on another one, that the person starts and ends. An address like http://127.0.0.1:8080, then "Test". Stopping a run does not end it |

A server on another PC of the network is added under "Add a cloud model", provider
"Another address".

A server or program of the person's own gets everything the model is given. The
example start lines and addresses there have not been tried with this program. Do
not tell the person that they work.

**What the engine must do.** Answer at `http://127.0.0.1:<port>` in the
OpenAI-compatible form: `GET /v1/models` lists the model, and
`POST /v1/chat/completions` streams and can call tools with structured
`tool_calls`. It must hold 32768 tokens or more at once. Without tool calls it
cannot be used. Helpful, not needed: the size of each request (`usage` in the
stream), thinking in `reasoning_content`, pictures, and llama-server's `/props`,
`/apply-template` and `/tokenize`.

**"Start my own engine program", field by field.**

- Program file: the engine's own `.exe`. If the person starts it with a `.bat` or
  `.ps1` file, read that file and take the program and its arguments out of it.
- Start line: one argument in each line, no quotation marks. `-c 32768` is two
  lines. Write `{port}`, `{model}` and `{context}` where those belong.
- It must listen at 127.0.0.1 only. Many engines need `--host 127.0.0.1` for that.
- Address: `http://127.0.0.1:` and a port nothing else uses.
- "Show what will be started" shows it. "Start it once and test" is the yes to
  exactly that. The person presses it, not you.

It has to be the server itself. A program that only hands its work to another one
(LM Studio's `lms`, `strata launch`, Docker, WSL) belongs to "It already runs".

**The test's list.** "Works", "Works, with a limit" (it says which) or "Does not
work" (it says why). Usual reasons: no tool calls (another chat template or tool
parser, or another model), a context that is too small (raise it in the engine),
or an address that others can reach.

**After an update of that engine** the run does not start and says so. Go to
"Repair", "Advanced", "Set up here before", look at it and test it again. The run
is kept.

**Checking by hand.** `curl http://127.0.0.1:<port>/v1/models` shows whether it
answers. A key goes only into the field "Key", never into the start line or a chat.

## Where things are

- Program: `%LOCALAPPDATA%\Programs\Persistence Harness`
- Data: `%LOCALAPPDATA%\Persistence Harness` (`logs` holds fault logs; `place.txt`
  says where the large files are)

## Licences

Parts made by others are listed in THIRD-PARTY.md.
