"""How a run takes up another size of its context, given to it by its owner while it was stopped
(context_resize). A larger one counts from the start on. A smaller one, too, unless the open context
holds more than it lets one hold: then the run begins with the size it had, that context is asked
for its last reply and ends in the usual way, and the next one begins with the new size. The engine
is started anew for it. The model is told of no size. Another model is taken up on the same way
(model_takeup)."""

from . import model_takeup, own_engine
from .config import Settings
from .life_folder import CONTEXT_RESIZE, change_in_force
from .settings_in_use import open_context, put


def most_held(s: Settings) -> int:
    """How much a context of these settings can hold and still go on."""
    if s.handover == "staged":
        return s.last_reply_at()
    return s.reply_ceiling_tokens - s.min_reply_tokens


def _set(h, values: dict) -> dict:
    """These settings, and in the run's engine too."""
    was = put(h, values)
    if getattr(h.server, "engine", None) is not None:
        h.server.engine = own_engine.of(h.s)
    if getattr(h.server, "locked_profile_digest", None) and h.s.strata_sha256:
        h.server.locked_profile_digest = h.s.strata_sha256
    return was


def begin(h) -> None:
    """At a start, before the engine is started. Where the open context holds more than the new size
    lets one hold, the run begins with the size it had, and its last reply is due."""
    kept = h.store.get(CONTEXT_RESIZE)
    note, h.size_after = change_in_force(kept, vars(h.s)), None
    if note != kept:
        h.store.set(CONTEXT_RESIZE, note)
    if note is None:
        return
    if note.get("swap"):
        model_takeup.begin(h, note)
        return
    ctx, held = open_context(h.store)
    if ctx is None or note.get("ctx") != ctx or not note.get("from") or held <= most_held(h.s):
        h.store.set(CONTEXT_RESIZE, None)
        return
    h.size_after = _set(h, note["from"])
    with h.store.tx():
        if ctx not in (h.store.get("turnover_asked"), h.store.get("turnover_due")):
            h.store.set("turnover_due", ctx)


def give_up(h) -> bool:
    """The engine did not start with the size or the model it had: the new one counts at once, and
    the context ends without a last reply. Whether there was such a one."""
    if model_takeup.given_up(h, at_once=True):
        return True
    new, h.size_after = getattr(h, "size_after", None), None
    if new is None:
        return False
    _set(h, new)
    return True


def end(h) -> None:
    """The context has ended, the next one is not begun: from here on the new size counts, or the
    new model works."""
    if model_takeup.end(h) or not give_up(h):
        return
    h.store.set(CONTEXT_RESIZE, None)
    if h.server is not None and not h.control.pc_in_use():
        h._stop_server()
        h._start_server()
