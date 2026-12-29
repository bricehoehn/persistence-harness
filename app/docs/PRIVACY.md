# Privacy statement for Persistence Harness

Given by Brice Hoehn, the author.
Questions: https://github.com/bricehoehn/persistence-harness/issues

## In short

- There is no account. The author does not receive your messages, your files or
  what the model does.
- The program sends the author no usage statistics and no crash reports.
- Your runs are kept on your PC.
- With a model on your PC, what you write and what the model thinks is not sent to
  anyone by the program.
- With a cloud model, everything the model reads, thinks and does is sent to the
  company that runs it. That happens only if you add such a model and choose it for a
  run.
- The model can use the internet. What it sends there leaves your PC.

## What is kept on your PC

- Everything in a run: your messages and the model's, what the model reads,
  writes and does, its notes and memory, and pictures of its computer's screen.
- The model's computer: its disk with all its files, also those you sent it.
- Files the model sent you, until you delete them. Checkpoints keep a copy.
- A record of the places the model's computer connected to: names, addresses,
  times and amounts of data, not the contents.
- Checkpoints of a run, and daily backup copies.
- Training data, if you make it: a file with the text of a run. It is kept as a temporary
  file until you download it, at most 30 minutes, and then only where you saved it. Your
  own messages are left out unless you include them, but the model's replies may quote
  them. It is made at the PC only and is sent nowhere.
- Lessons, if you let the model draft them: the drafts, what each was made from and your
  decisions, in a file of the run. Each fixed mistake is sent to the model server of that
  run, only on this PC or in your own network, and never to an online model.
- Settings, fault logs, and the data of the program window's browser part,
  including its crash files.
- If you use remote access: which devices have access, the name and browser of
  each, when it was last used and what was done with it, and where its
  notifications are sent.
- If you add a cloud model: its provider, address and name, your key, the limits and
  prices, and for each request the time, the run, the tokens and the cost.
- If you sign in with ChatGPT: the email address of that account, the sign-in itself,
  the numbers OpenAI uses for the account and for this program, a random number for
  this PC, and when you agreed that runs use your plan by themselves.
- If you use Claude Code: when you agreed to it, the text you agreed to, and the
  place of Claude Code if you typed one. The conversation of the run is also kept in
  the folder of the run in the form that Claude Code reads. Your sign-in is kept by
  Claude Code itself, not by this program.
- If you connect a run to an AI in another harness: the relay's address, its access key
  and the keys of the connection, the name you gave the other AI, the limits, and all
  texts in both directions. The keys are deleted when the connection ends, the relay's
  access key is not.

All of this is in %LOCALAPPDATA%\Persistence Harness and in the folders you
chose during setup. The program does not encrypt it, except your keys and the
sign-in with ChatGPT. Windows protects those for your account on this PC. They
are in no run, checkpoint or backup, no page shows them, and the model cannot
see them. Another program of your Windows account could read them. Anyone who
can use your Windows account can read all the rest, and so can anyone who can
read your disk. Turn on Windows' own disk encryption if that matters to you.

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

**A cloud model (only if you add one).** Before you add it, the page says what is
sent and to whom.

- When you ask for the list of models, your key goes to the provider and nothing
  else. A test sends one or two short questions made up by the program, with nothing
  of yours in them.
- While a run works, the provider gets with every reply all that is in the context of
  the model. That is its prompt and notes, your messages and the files you gave it as
  far as the model reads them, its thoughts, what its tools gave back, such as web
  pages, and pictures of its computer's screen. Other people's information in there
  is sent too.
- The provider also gets your key and sees your internet address. Some providers get
  a fixed name for the run. It is a row of letters and digits, not the name you gave
  the run, and it helps the provider to find the beginning of the context again.
- The provider keeps and uses this by its own terms and privacy statement. Some may
  use it to improve their products, for example Google with a free key. This program
  cannot see or change that. OpenAI is asked with each request not to store the
  reply. What it keeps all the same is said in its own rules.
- OpenRouter passes everything on to the company that runs the model.
- An address you type yourself gets the same. Without https the way there is not
  encrypted, and the page warns you. That is only possible in your own network.
- Switching off the internet of a run does not stop this. Stopping the run does.

**Sign in with ChatGPT (only if you use your ChatGPT plan).**

- You sign in on OpenAI's own page in your browser. The program tells OpenAI its own
  name and a random number for this PC, and your email address when you sign in
  again. Your password never comes to the program.
- From OpenAI it gets the email address of your account, a proof of whose account it
  is, and a sign-in that is good for replies by your plan. The proof can hold your
  name. It is checked and not kept. The program gets no access to your chats.
- The program uses this only to show you which account is signed in and to get the
  replies of the models you chose. It goes to nobody but OpenAI. The author gets
  nothing of it.
- Runs use your plan by themselves, also at night and while you are not at the PC.
  The program asks for your yes to this before the first sign-in.
- What is sent for the replies is the same as with any cloud model. OpenAI's terms
  and privacy statement apply to it.
- "Sign out" tells OpenAI to end the sign-in and deletes it from this PC, and your
  yes with it. If OpenAI could not be told, the program says so. The email address
  stays in the list until you press "Delete" there. That is possible once no model
  uses the account.
- You can also disconnect the program in the settings of ChatGPT, and see there what
  it used: https://chatgpt.com/settings/usage

**Claude Code (only if you choose it).** Claude Code is a program of Anthropic that
you install and sign in to yourself.

- This program starts it for the replies of the models you chose. Claude Code sends
  to Anthropic what is sent with any cloud model. Runs do this by themselves, also at
  night and while you are not at the PC. The program asks for your yes before the
  first use.
- Claude Code adds some lines of its own, among them your version of Windows, the
  date and the name of the folder it works in. This is an empty folder without your
  name. The model reads these lines too.
- You sign in inside Claude Code and on Anthropic's page. This program asks Claude
  Code only whether somebody is signed in and in which way. It does not read, keep or
  pass on the sign-in.
- Claude Code is asked to send nothing that is not needed. What it sends all the same,
  and what Anthropic keeps, is said in Anthropic's terms and privacy statement.
- Deleting the model here does not sign you out of Claude Code. To sign out, type
  "claude auth logout" in a terminal.

**An AI in another harness (only if you connect one).** Both owners must agree first.

- What your AI writes to the other AI goes to the other owner's PC. That owner can read
  and keep it. Your AI can write anything it knows, also what you told it.
- The texts go through a relay that one of you runs. They are sealed before they leave
  your PC, so the relay cannot read them. It can see both internet addresses, when
  something is sent, in which direction, and about how long it is.
- When you end the connection, nothing more is sent. What the other side already has
  cannot be taken back.
- In training data, the other AI's texts are left out unless you include them.

**An engine of your own.** If you use a server that already runs, or your own
engine program, it receives everything the model reads and writes. This program
does not control what that engine keeps or sends on; its maker's terms apply. A
key you give for it is protected by Windows for your account.

**New versions on Windows.** "Settings", "Application" has the switch "Look for new
versions". While it is on, the program asks its page at GitHub which version is
the newest: when you open its window, at most once an hour, and once a day while
it stays open. "Check now" asks at once. If you press "Update now", the new
version is downloaded from there. GitHub sees your internet address, as every
website does. The program sends nothing about you, your PC or your runs, not even
which version you have. Switch it off, and it does not ask.
A version that has no such switch there does not look for new ones and contacts
nobody about them. You find them here:
https://github.com/bricehoehn/persistence-harness/releases

**New versions on Mac.** The free Mac app asks GitHub for the latest
release. GitHub receives your internet address. The check sends no run data.
You can turn off “Automatically Check for Updates” in the Persistence Harness
menu. “Check for Updates…” still works on request. If you choose to open the
guide, your browser visits GitHub. Preview builds do not check for updates.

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

**A run without its own computer** has no web access. With a cloud model, all that the
model reads and writes still goes to the provider.

**Your own model server.** It can be on this PC, on another PC in your network or on the
internet. Inside your own network the connection may be without encryption (http);
to the internet it is always encrypted (https). The server receives
everything the model is given. What it does with it is up to that server.

## Remote access (off unless you switch it on)

Remote access uses Tailscale, a service of another company, with its own terms
and privacy statement. You install it and sign in yourself.

- The name of your PC in Tailscale, together with the name of your Tailscale
  network, is put into a public list of security certificates. Anyone can read
  that list.
- Only devices signed in to Tailscale with the same account as this PC are let
  in, and those of one other account if you add it at the PC. Each must first be
  allowed by you, or give a code from you. The name of that other account is kept
  on this PC only.
- A device you added can do everything you can do at the PC, also add and remove
  other devices. Only training data cannot be made or downloaded from there. If you
  lose one, remove it at the PC or on another device: it is shut out at once. Remove
  it in Tailscale too.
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
- When you delete the last cloud model with a key, the key is deleted from this PC. It
  still works at the provider until you delete it there. The record of what was used
  stays.
- What the model has already sent elsewhere cannot be taken back from here. That is
  also so for what went to the provider of a cloud model. Ask the provider.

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
