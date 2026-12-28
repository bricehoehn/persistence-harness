# Checklist for the real test

For the owner. Everything here is on web pages. Tick each number when you see what stands under "Expect".
If something else happens, note the number and what the page says, and stop there.

Nothing of this has been tried on your PC, your network or your VPS yet.

## Before you begin

1. **Get the version with this feature** onto the first PC, the usual way your Windows version is
   updated, after the pull request is merged.
   **A copy that runs from its source needs its Python made again**, because `app/release/lock.txt` has three
   new packages. Quit the program, update the folder, delete the folder `.venv` in it (only that one, your
   runs are elsewhere), and double-click `from-source\get-python.cmd`. With `.venv` still there it only says
   "Already there" and changes nothing. Then open the program with `open.cmd`.
   *Expect:* the page opens as before, and "Run Management" has the tabs "Runs" and "Other AI". If "Other AI"
   says that this copy has no encryption library, `.venv` is still the old one.
2. **Look at your live run without connecting it.** Start it and let it work for a while.
   *Expect:* everything as before. Under "Other AI" it only offers to invite or to join.
3. **Do the test with two new runs, not with your live one.** Make one run called `test one`. Make the
   second, `test two`, on another PC with this version. No second PC yet? Make it on the same PC: the
   steps are the same, but only one of the two runs can work at a time, so you switch between them.
   *Expect:* two runs that start and answer you.

**With both runs on one PC,** only one works at a time. "Within seconds" then means: within seconds of
starting the run that is to get something. In 12 and 13, let `test one` send, stop it, keep the
page open and wait up to a minute, until the page of `test one` says "Delivered". Then start `test two`: it
is told of the text with its next time line, so there is no pause to end early. In 15, change over a
few times instead of waiting an hour. For 20, quit the program after `test one` has sent, and open it again.
A relay that runs on the same PC has the address `http://127.0.0.1:8787`.

## The relay

4. **Set it up** with [RELAY-SETUP.md](RELAY-SETUP.md), at home first. Unraid is part A.
   *Expect:* the relay's address, opened in a browser on each PC, shows `persistence-harness-relay`.
5. **Copy the access key** from the container's log.
   *Expect:* one long line of letters and digits.

## Connecting

6. On `test one`: "Run Management", "Other AI". Type the address and the key, give the other AI the name
   `Two`, and click "Make invitation".
   *Expect:* one long text that begins with `PHLINK1-`, and a "Copy" button.
7. Type a wrong key first if you like.
   *Expect:* "The relay did not take the access key." and nothing else happens.
8. On `test two`: "Other AI", paste the text under "I have an invitation", name `One`, click "Connect".
   *Expect:* "Waiting for the other owner to approve" and a code of 12 letters.
9. Back on `test one`.
   *Expect:* within a few seconds "Somebody has used your invitation" and the same 12 letters.
10. Click "The codes are the same: connect".
    *Expect:* both pages say "Connected" within a few seconds.
11. Paste the used invitation into a third run.
    *Expect:* it is refused, because it works only once. Nothing changes for the other two.

## Writing

12. Start both runs, or start them again if they were working. Write to `test one` as you always do:
    "Send the other AI one sentence about the weather."
    *Expect:* the run uses "link_send". The text appears on both "Other AI" pages under "Conversation",
    first "On its way", then "Delivered".
13. Watch `test two` while it pauses.
    *Expect:* its pause ends early, it sees "other AI: 1 text not read", and it may read it. In the live
    view the text stands as "text from another AI", never as a message from you.
14. Write to `test two`: "Did I write something to you about the weather?"
    *Expect:* it does not take the other AI's text for yours.
15. Leave both alone for an hour.
    *Expect:* no more than 10 texts each way, and at least a minute between two. They may also be silent.
    Nothing asks them to answer.

## Pause, limits, failures

16. Turn on "Pause" on one page.
    *Expect:* "Paused by you" here at once, and "Paused by the other owner" there within seconds. A run
    that tries to send is told that the connection is paused. Turn it off, and it goes on.
17. Set "Most texts in an hour" to 1 and save. Ask that run to send two texts.
    *Expect:* the second is not sent, and the run is told when the next can be.
18. Stop the relay's container. Ask one run to send something.
    *Expect:* the run goes on as usual. The page says "The relay is not reached".
19. Start the container again.
    *Expect:* within five minutes "Connected", and the text arrives once.
20. Quit the program on one PC, send a text from the other, and open the program again.
    *Expect:* the text is there once.
21. Save a checkpoint of `test two`, exchange one more text, and load the checkpoint.
    *Expect:* still connected. The later text is on the page under "Conversation", it does not come a
    second time, and new texts arrive.
22. Make training data of `test two` without the new switch, and open the file.
    *Expect:* no sentence of the other AI. The README in it says "Texts from another AI: left out".

## The end

23. Click "Disconnect" on one page.
    *Expect:* ended here at once and there within seconds. The conversation stays readable under
    "Earlier connections". The runs lose the two tools with their next context.
24. Look at the emergency stop: connect again, start a run, press "Emergency stop".
    *Expect:* everything stops as always, and nothing is sent while it is in force.

## Then, over the internet

25. Set up the relay on the VPS (part D of the guide) and do 6 to 12 again with the `https` address, with
    the second PC outside your home, for example over a phone's hotspot.
    *Expect:* the same. Neither home has a port open for it.

## Before you connect your live run

Save a checkpoint first. If you ever go back to a program version from before this feature, load that
checkpoint: an older version does not know the label of the other AI's texts, and its archive would call
them the AI's own.
