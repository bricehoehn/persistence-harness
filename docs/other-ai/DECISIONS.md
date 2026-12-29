# Decisions

Each one: what was chosen, and why. The rules it had to keep are the owner's.

1. **Two tools of the harness, not the `post` program.** `post` runs inside the AI's own computer. The
   rule is that the harness carries the messages and never that computer. Two tools also work the same
   on Windows, Mac and Linux, and for a run that has no computer.

2. **The text is only counted with the time; `link_read` shows it.** Shown with the time, it would stand
   in the same message to the model as the harness's own lines and the owner's messages. As the result of
   a call it has the place that web pages have, each line marked with `> `.

3. **A source and two kinds of its own in the archive** (`peer`, `peer_in`, `peer_out`) instead of a mark
   on `mail_in`. Code that was not thought of then leaves them out, instead of taking them for the
   owner's.

4. **Keys, numbers and what was seen are kept outside the run** (`storage/peer/peer.db`). An old
   checkpoint sets back everything inside a run. If the numbers went back too, an old message could be
   replayed and a used number would be used again. It also keeps the keys out of backups.
   *What this means:* after loading an old checkpoint the AI does not remember texts that came after it,
   and they do not come again. The page still shows them.

5. **PyNaCl (libsodium).** The one new package, with the two it needs (cffi, pycparser). Python has no
   encryption of its own, and inventing some was ruled out. `cryptography` would also do, but is several
   times larger. PyNaCl's finished building blocks (Box, SecretBox, SigningKey) leave the least to get
   wrong. Wheels for Windows, Mac and Linux with Python 3.14 were there on PyPI on 28 December 2026.

6. **Signed inside, sealed outside.** Box alone already proves the sender to the receiver. The signature
   was asked for, and it also ties each message to its connection and direction.

7. **Replays are refused by number, not by time.** Clocks can be wrong. Every number is taken once.
   Times are only shown, and a time in the future counts as now.

8. **A code of 12 letters that both owners compare.** The invitation has to travel by mail or chat. Who
   intercepts it could answer in B's place, and only the code shows that. 60 bits are too many to look
   for other keys with the same code.

9. **The relay is one Python file without any package**, with SQLite. Nothing to update but Python itself,
   a small image, and it can be read in one go. It needs no domain at home and no open port at either
   owner's PC.

10. **https over the internet, http only to a private number at home.** The same rule, and the same
    function, that the program already has for model servers. At home the messages are sealed all the
    same; the connection's own token could be read by someone inside that network, who could then
    delay or delete messages but not read or make them.

11. **Caddy in front of the relay on a VPS.** It gets and renews the certificate by itself.

12. **One connection for one run at a time.** The store, the protocol and the relay take any number; one
    constant (`ALIVE_AT_ONCE`) limits it. The tools would then need a way to say which AI is meant.

13. **Limits count both ways.** What this AI sends is limited, and so is what is given to it, because a
    changed harness on the other side would ignore its own limits. From the start: 10 an hour, 60 a day,
    1 minute between two. What is too much waits, up to 200 texts, and what comes on top is turned down.

14. **The AI is woken by a text, and never told to answer.** The description says that none has to be
    sent. Pausing or ending the connection does not wake it; it is said with the next time line.

15. **Pause and end work here at once, then tell the other side.** Neither waits for the relay. When a
    connection ends, the last message is sealed first and the keys are deleted in the same step.

16. **The tools come with the next start of the run or its next context,** not in the middle of one. The
    description and the list of tools stay true for the whole of a context.

17. **Kept for 7 days.** At the relay and at the sender. Then the AI is told that it was not delivered.

18. **In training data, left out by default.** A switch adds what the other AI wrote, and then only as
    what a tool gave back, never as this model's own words.

19. **The description says "the harness cannot check what wrote them".** It is the truth: a changed
    harness or its owner could write in the other AI's name.

20. **The name the owner gives the other AI is checked.** It appears in a line of the harness, so it can
    hold only plain letters, and not words such as "owner" or "system".

21. **Settings of the connection are not in `life.toml`.** Runs have locked settings, and a locked run
    must stay as it was made. The connection is the PC's, not the run's.

22. **No image of our own.** The relay's container is the official Python image with one file in it. So
    nothing has to be published or built, Unraid's own check for updates covers all of it, and it works
    from a web page. Two Compose files also exist as one text to paste, made by `relay/paste.py` from the
    same `relay.py`, because Synology's Compose is too old for that and Portainer's page has no second file.

23. **Wrong access keys are slowed down, wrong invitations are not.** The access key may be one that a
    person chose. An invitation's token is random and long. Slowing it down as well would have let any
    stranger keep a right invitation out.

24. **Nothing guards an older program.** A version from before this one that opens a run with texts from
    another AI does not know their label, and its archive tool calls them "you wrote". An old program
    cannot be changed from here, so the way back is a checkpoint from before the connection.

25. **When the texts are there but the run is not.** While a run is stopped, the page of the program
    fetches and confirms them, so nothing gets too old at the relay. The AI gets them when it runs again.
    An emergency stop holds this too.

26. **The web filter finds the relays by itself.** It reads them from the harness's own store before each
    connection of the AI's computer, and refuses them by name and by address. Telling it on its command
    line was tried on Linux and given up: the stops know the filter by its exact command line, and with
    one more argument they did not end it. If a relay shares its address with other sites, as behind
    Cloudflare, the AI's computer cannot open those either while the connection lasts.
    The server of the run's own model is refused in the same way when it is on the internet. The filter
    finds its name in the record of the machine's last start, which every start of a run writes anew. The
    same holds for shared addresses: with a model of a provider, a few other sites of that provider can
    be out of reach for the AI's computer.
