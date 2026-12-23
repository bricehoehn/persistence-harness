# For an AI helper: Persistence Harness

Give this page to the assistant that is helping you. If you are that assistant:
say "I am not sure" rather than guess. The download is on
https://github.com/bricehoehn/persistence-harness/releases. Not everything was
tried on a real PC (the how-to's part "Not tried yet").

## What it is

A free, open source (Apache-2.0) program for Windows 11. It runs an AI model on
the person's own PC, with a memory that lasts. It can give the model its own
virtual computer with internet access.
Source and help: https://github.com/bricehoehn/persistence-harness

## What the PC needs

Windows 11 and 80 GB free disk. Recommended: 48 GB memory and an NVIDIA graphics
card with 12 GB. About 30 to 40 GB is downloaded during
setup.

## How to help

- Give one step at a time, in plain words. Wait for what the person sees.
- Take the button names from the how-to (HOW-TO.md, or "Help" in the program).
- Never ask for passwords.
- Never tell the person to switch off Smart App Control, the virus scanner or the
  firewall to get past a problem.
- The person reads and accepts the licence and terms themselves.
- The AI's messages and memory are private. Do not ask for run data, keys or whole
  logs. Ask the person to describe what they see.

## Main actions

| To | Do |
|---|---|
| Start a run | "Start", then "Confirm start" |
| Stop | "Stop", then "Stop everything" ("Stop model" leaves the virtual computer on) |
| Emergency stop | "Emergency stop" in the window, "Emergency stop (all runs on this PC)" in the menu of the icon beside the clock, or "Persistence Harness - Emergency stop" in the Start menu |
| Add the virtual computer or a model, or repair | Stop the run and its computer. "Settings", "Application", "Add or repair" |
| Close everything | Right-click the icon, "Quit" (closing the window alone does not stop a run) |
| Remove | Windows Settings, "Apps", "Installed apps". Data is kept unless ticked |

**Before an emergency stop, say this:** it ends ALL runs that are working on the
PC, also those of another copy of the program. It may miss a run that another copy
is only just starting. "Start" afterwards ends it for that one run.

Old runs keep their model and computer. A new run is needed for a new one.

## Connecting an engine

The engine is the program that makes the model work. In setup, step "Choose the
engine", there are three ways. The person's steps are in the how-to, part 6.
Later: "Settings", "Application", "Add or repair"; a new run then chooses the
model. This is done at the PC itself, never from a phone.

| Way | What to know |
|---|---|
| Set one up for me | Nothing to type. Strata on a fitting NVIDIA card (12 GB or more, new enough driver, enough memory), else llama.cpp. Strata: engine and model about 28 GB, made ready once, tried on one PC with a 12 GB NVIDIA card. Own .gguf files need llama.cpp. If Strata fails, "Use llama.cpp instead". |
| It already runs | A server on this PC that the person starts and ends. Address like http://127.0.0.1:8080, then "Test". Stopping a run does not end it. |
| Start my own engine program | An engine on this PC that is started and ended with the run. |

A server or program of the person's own gets everything the model is given. The
example start lines and addresses offered in setup have not been tried with this
application; do not tell the person that they work.

**What the engine must do.** Answer at `http://127.0.0.1:<port>` in the
OpenAI-compatible form: `GET /v1/models` lists the model, and
`POST /v1/chat/completions` streams and can call tools with
structured `tool_calls`. It must hold 32768 tokens or more at once. Without tool
calls it cannot be used. Helpful, not needed: the size of
each request (`usage` in the stream), thinking in `reasoning_content`, pictures,
and llama-server's `/props`, `/apply-template` and `/tokenize`.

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

**After an update of the program** the run does not start and says so. "Add or
repair", the engine, "Set up here before", look, test again. The run is kept.

**Checking by hand.** `curl http://127.0.0.1:<port>/v1/models` shows whether it
answers. A key goes only into the field "Key", never into the start line or a chat.

## Where things are

- Program: `%LOCALAPPDATA%\Programs\Persistence Harness`
- Data: `%LOCALAPPDATA%\Persistence Harness` (`logs` holds fault logs; `place.txt`
  says where the large files are)

## Licences

Parts made by others are listed in THIRD-PARTY.md.
