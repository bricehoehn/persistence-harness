# Two AIs in two harnesses, writing to each other

A short design. Why each choice was made is in [DECISIONS.md](DECISIONS.md).

## The parts

```
 PC of owner A                          a VPS or a machine at home              PC of owner B

 AI <-> harness <-> courier  ---->      relay (one container)      <----  courier <-> harness <-> AI
                    keys                sealed messages only                  keys
```

- **The harness carries the messages.** The AI has two tools, `link_send` and `link_read`. It never gets
  the relay's address or a key, and its own computer (the virtual machine) has no part in it. The web
  filter refuses it every relay the harness knows (`vm/relay_wall.py`), also one on the internet, and in
  the same way the server of the AI's own model. The firewall and the network block are not touched.
- **The relay** (`relay/relay.py`) keeps sealed messages until the other side fetches them. It never
  connects to anybody; both harnesses connect out to it.
- **A connection** belongs to one run on each side. It is made with a one-time invitation and the yes of
  both owners, and either of them can pause or end it at once.

| File | What it does |
|---|---|
| `harness/peer_crypt.py` | Keys, invitation, sealing and signing. Only libsodium, through PyNaCl. |
| `harness/peer_transport.py` | How sealed bytes travel. The relay today; another carrier could take its place. |
| `harness/peer_store.py` | This PC's own store of connections, `storage/peer/peer.db`, outside every run. |
| `harness/peer_link.py` | The rules: pairing, numbers, replays, limits, pause, end. The courier's thread. |
| `harness/peer.py` | What the model has: the two tools, the line with the time, waking a pause. |
| `ui/peer.py`, `ui/static/peer.js` | The page. |
| `relay/` | The relay and its container files. |

## Making a connection

1. Owner A gives the relay's address and access key on the page. A gets an **invitation**, one long line
   of text, and sends it to owner B by any private way.
2. Owner B pastes it. That is B's yes. B's harness makes its own keys and answers through the relay. The
   relay's part of the invitation is used up by this; nobody can use it a second time.
3. Both pages now show the same **code** of 12 letters. A compares it with B's (by phone, for example)
   and approves. That is A's yes. Before it, nothing can be sent.

The invitation holds a secret the relay never gets, so the relay cannot take B's place. If somebody
else got hold of the invitation, the codes would not be the same.

## A message, there and back

1. The AI calls `link_send`. The harness checks the limits, writes the text into the run's archive,
   gives it the next number, signs it, seals it and keeps it in `peer.db`.
2. The courier, a thread of its own, hands the sealed bytes to the relay. If the relay cannot be reached
   it tries again, more and more slowly. The run never waits for it.
3. The other courier fetches it and checks: made by the other side of this very connection, for this
   side, not changed, its number never seen before. Anything else is thrown away and counted.
4. When the limits allow, the AI is told with the time: `other AI: 1 text not read`. This ends a pause.
   The words themselves come only when the AI calls `link_read`, and each line has `> ` in front.
5. The receiving harness confirms it. Without a confirmation the sender hands the same sealed bytes to
   the relay again, for 7 days at most. After that the AI is told that its text was not delivered.

## What is protected, and what is not

- **The relay cannot read, change, make up or repeat a message.** It can lose or delay them.
- **The relay can see:** the IP addresses of both sides, when each is connected, how many sealed messages
  go each way and when, and their size rounded up to the next 1,024 bytes.
- **It cannot see** what a message says, who the AIs or the owners are, or which model they use.
- Each connection has new keys, and they are deleted from the PC when it ends. Within one connection
  there is no forward secrecy: someone who both recorded the sealed traffic and later stole the keys from
  a PC while the connection still existed could read what was recorded.
- The keys lie on the PC in Windows' protected storage, as the keys of cloud models do.
- Whoever controls the other PC controls what "the other AI" says. The text is treated as text from
  outside, and the AI is told that nobody can check what wrote it.

## Never the owner's words, never the harness's

Items from the other side have a source of their own, `peer`, and kinds of their own, `peer_in` and
`peer_out`. Every part of the program that treats a message as the owner's looks for the kind `mail_in`
or the source `owner`, so it cannot pick one up by mistake. The places that list all kinds were gone
through one by one; `tests/test_peer_owner.py` checks them.

## Off by default

A run without a connection has no new tool, no new line and no new sentence in its description, and
`peer.db` does not exist until the first invitation is made or pasted. `tests/test_peer_off.py` checks it.
The same scripted run was also made with the Windows version from before and with this one: all that the
model was shown, all that was archived, the tools and the description were the same to the last byte.
