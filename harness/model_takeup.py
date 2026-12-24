"""How a run takes up another model, given to it by its owner while it was stopped (model_swap).

No model takes over a context in which another one has replied: neither the engine's saved state nor
what a provider hid in its replies means anything to it. So the one it had starts once more, writes
its last reply with everything still in view, the context ends in the usual way, and the new model
begins the next one with that and the notes. Where the one it had cannot be asked any more, the
context ends without a last reply, as one that ran out of room does. A context in which nobody has
replied yet goes over as it is, with its beginning made anew.

Nothing of it is said to the model, and nothing stands where it can read. The owner's log and the
list of contexts say which model was at work when (`MODELS`)."""

from dataclasses import dataclass
from pathlib import Path

from .control import owner_log
from .life_folder import CONTEXT_RESIZE
from .settings_in_use import open_context, put
from .store import Store


MODELS = "models_at_work"
TRIES = 3
LONGEST_WAIT = 60
NOT_WRITTEN = "none was written"
NOT_SHOWN = "[a picture is not shown here]"
_COUNTS = ("unavailable_streak", "running_failures", "failed_request", "restarted_for")


@dataclass
class After:
    """The new model, ready and not started, while the one before it is still at work."""

    settings: dict
    server: object
    model: object
    failures: int = 0


def begin(h, note: dict) -> None:
    """At a start, before an engine is started. The new model is the one that `h` was built with."""
    ctx, _ = open_context(h.store)
    _nobody_waits(h)
    if ctx is None or note["ctx"] != ctx:
        _at_work(h, note, _next_context(h))
    elif note["from"] and _replied(h, ctx):
        _bring_back(h, note)


def _bring_back(h, note: dict) -> None:
    """The model it had, for its last reply."""
    ctx, now = note["ctx"], put(h, note["from"])
    try:
        if h.connect is None:
            raise ValueError("nothing here can start it")
        server, model = h.connect(h.s)
    except (ValueError, OSError, RuntimeError) as error:
        put(h, now)
        h.store.set(CONTEXT_RESIZE, {**note, "from": None})
        h._log(f"the model before cannot be asked for its last reply: {type(error).__name__}")
        return
    h.takes_over = After(now, h.server, h.model)
    _change(h, server, model)
    with h.store.tx():
        if ctx not in (h.store.get("turnover_asked"), h.store.get("turnover_due")):
            h.store.set("turnover_due", ctx)


def _replied(h, ctx: int) -> bool:
    row = "SELECT 1 FROM messages WHERE context_no=? AND role='assistant' LIMIT 1"
    return h.db.execute(row, (ctx,)).fetchone() is not None


def replied(folder: Path) -> bool:
    """Whether the open context of a stopped run has a reply, so that a last one is asked for."""
    path = folder / "data" / "life.db"
    if not path.is_file():
        return False
    store = Store(path, read_only=True)
    try:
        ctx, _ = open_context(store)
        return ctx is not None and _replied(store, ctx)
    finally:
        store.close()


def _next_context(h) -> int:
    return h.db.execute("SELECT COALESCE(MAX(no), 0) + 1 FROM contexts").fetchone()[0]


def _change(h, server, model) -> None:
    h.server = h.health.server = server
    h.model = model
    h.notes.count_with(model)
    h._model_checked, h._stamp, h._after_start = False, None, None


def _nobody_waits(h) -> None:
    """What the run waited for with one model is nothing to the other."""
    with h.store.tx():
        h._waits_forgotten()
        for name in _COUNTS:
            if h.store.get(name):
                h.store.set(name, None)


def given_up(h, *, at_once: bool = False) -> bool:
    """Called with each failure of the model at work. Whether that was the one before, which is now
    not asked any more: the new one is at work, and the context ends without a last reply."""
    after = h.takes_over
    if after is None:
        return False
    after.failures += 1
    if not at_once and after.failures < TRIES:
        return False
    h._log("the model before did not answer: its context ends without a last reply")
    h.store.set(CONTEXT_RESIZE, {**h.store.get(CONTEXT_RESIZE), "from": None})
    _goes_over(h)
    return True


def _goes_over(h) -> None:
    after, h.takes_over = h.takes_over, None
    h._stop_server()
    put(h, after.settings)
    _change(h, after.server, after.model)
    _nobody_waits(h)


def before_request(h, ctx: int) -> str | None:
    """With the new model at work and a context open that is not its own: that one ends, or is made
    its own. What the step did, or None: go on and ask."""
    if h.takes_over is not None:
        return None
    note = h.store.get(CONTEXT_RESIZE)
    if not (isinstance(note, dict) and note.get("swap") and note["ctx"] == ctx):
        return None
    if _replied(h, ctx):
        h._end_without_recap(ctx, NOT_WRITTEN)
        return "closed"
    system, version = h._system_now(ctx == 1)
    h._begins_anew(ctx, system, version)
    _at_work(h, note, ctx)
    return None


def end(h) -> bool:
    """The context has ended and the next one is not begun. Whether another model begins it."""
    note = h.store.get(CONTEXT_RESIZE)
    if not (isinstance(note, dict) and note.get("swap")):
        return False
    if h.takes_over is not None:
        _goes_over(h)
    _at_work(h, note, _next_context(h))
    if h.server is not None and not h.server.running() and not h.control.pc_in_use():
        h._start_server()
    return True


def _at_work(h, note: dict, ctx: int) -> None:
    before, name = note["names"]
    with h.store.tx():
        known = h.store.get(MODELS) or [{"ts": None, "from": 1, "name": before}]
        h.store.set(MODELS, [*known, {"ts": h.clock(), "from": ctx, "name": name}])
        h.store.set(CONTEXT_RESIZE, None)
    owner_log(h.s.owner_log_path, "model_changed", model=name, before=before, context=ctx)
    h.report(f"{name} is at work from context {ctx} on")


def shown(h, messages: list[dict]) -> list[dict]:
    """The messages of a context for a model that sees no pictures, in a run with one that does before
    or after it: a picture of its record that it opens, or one sent for the other, is a line of
    text."""
    if h.s.supports_images or not (h.takes_over or h.store.get(MODELS)):
        return messages
    return [
        {**one, "content": [_words(block) for block in one["content"]]} for one in messages
    ]


def _words(block: dict) -> dict:
    return {"type": "text", "text": NOT_SHOWN} if block.get("type") == "image" else block
