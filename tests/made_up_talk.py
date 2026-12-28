"""Two whole runs in two programs, each with its own PC folder, and the relay in a third, in real time:

    python tests/made_up_talk.py <empty folder>

Each run is harness.build and Harness.run as they are, with a made-up model. The first writes and pauses
for half an hour. The second pauses for half an hour too and has to be woken by the text. It reads it and
answers, and the first is woken by the answer. Ends with 0 when all of that came within a minute."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "relay")]
KEY = "made-up-access-key-of-the-talk"


def one_run(home: Path, run: Path, first: bool) -> None:
    from harness import peer_store
    from harness.build import build
    from harness.config import Settings
    from harness.embed import HashEmbedder
    from harness.model import ScriptedModel, say, text, tool_use

    peer_store.home = lambda: home
    peer_store.protect = peer_store.unprotect = lambda raw: raw
    pause = say(tool_use("p1", "pause", minutes=30))
    if first:
        script = [say(tool_use("s1", "link_send", text="Are you there?")), pause, say(tool_use("r1", "link_read"))]
    else:
        script = [pause, say(tool_use("r1", "link_read")), say(tool_use("s1", "link_send", text="Yes, I am here."))]
    script += [say(text("Done."))] * 20
    said = []
    model = ScriptedModel(script)
    settings = Settings(data_dir=run / "data", world_dir=run / "world", door="none", poll_seconds=1.0)
    h = build(settings, model, "", embedder=HashEmbedder())
    h.run(max_steps=7)  # the seventh is the one after the last word
    # The courier still has to bring the last text and its confirmation away.
    from harness.peer_link import Courier, Links
    links = Links()
    courier = Courier(links, links.of_run(run, peer_store.begun(h.db))[0]["id"])
    until = time.monotonic() + 15
    while time.monotonic() < until:
        courier.work(1.0)
        if all(m["state"] in ("got", "taken") for m in links.conversation(courier.made)):
            break
    courier.close()
    for row in h.db.execute("SELECT kind, source, text FROM items WHERE kind IN ('peer_in', 'peer_out') ORDER BY id"):
        said.append(list(row))
    (home / "said.json").write_text(json.dumps(said), "utf-8")


def main(place: Path) -> int:
    import relay as program
    from harness import peer_store
    from harness.peer_link import Courier, Links

    peer_store.protect = peer_store.unprotect = lambda raw: raw
    sides = []
    for name in ("one", "two"):
        home, run = place / f"{name}-pc", place / name
        home.mkdir(), run.mkdir()
        sides.append((home, run, Links(home)))
    server = program.Server(program.Relay(program.Settings({"RELAY_DATA": str(place / "relay"), "RELAY_KEY": KEY})), ("127.0.0.1", 0))
    import threading
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    (_, run1, one), (_, run2, two) = sides
    two.accept(run2, None, one.invite(run1, None, f"http://127.0.0.1:{server.server_address[1]}", KEY, "Two"), "One")

    def row(links, run):
        return links.of_run(run, None)[0]

    def work(links, run):
        courier = Courier(links, row(links, run)["id"])
        courier.work()
        courier.close()

    work(one, run1)
    one.approve(row(one, run1)["id"], row(one, run1)["code"])
    work(one, run1), work(two, run2)
    began = time.monotonic()
    programs = [subprocess.Popen([sys.executable, "-B", __file__, str(home), str(run), which], env=os.environ | {"PYTHONUTF8": "1"})
                for (home, run, _), which in zip(sides[::-1], ("second", "first"))]
    try:
        codes = [p.wait(70) for p in programs]
    finally:
        for p in programs:
            p.kill()
    took = time.monotonic() - began
    said = [json.loads((home / "said.json").read_text("utf-8")) for home, _, _ in sides]
    server.shutdown()
    print(f"programs ended with {codes} after {took:.1f} s; {said}")
    right = [[["peer_out", "self", "Are you there?"], ["peer_in", "peer", "Yes, I am here."]],
             [["peer_in", "peer", "Are you there?"], ["peer_out", "self", "Yes, I am here."]]]
    return 0 if codes == [0, 0] and said == right and took < 60 else 1


if __name__ == "__main__":
    if len(sys.argv) == 4:
        one_run(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3] == "first")
    else:
        sys.exit(main(Path(sys.argv[1]).resolve()))
