"""The door as a program on the model's machine (Settings.door "app", the default for a new life with
the model's machine): the door between the model and the outside mailbox is an ordinary program there, not
a tool of the model's, and nothing of it is in the model's description or tool list. Like a mail program that
fetches from a server: a message's text stays outside the model's machine until the model asks for it.

On the model's machine, set up once (`PostMachine.set_up`; nothing already there is overwritten):

  ~/Post/README                       how it works, in a few lines
  ~/Post/inbox/                       one file per message that arrived, named by the time it was
                                      sent (2026-12-14_05-30-12_UTC-6): no text, no picture; while
                                      it is not read, the one line UNREAD_LINE, then empty
  ~/Post/requests/                    `post read N` leaves a request here (made by `post`) ...
  ~/Post/read/                        ... and keeps the text it fetched here (made by `post`)
  ~/Post/outbox/                      a text file put here is sent out ...
  ~/Post/sent/                        ... and then moved here
  ~/.local/bin/post                   the program (a plain bash script)
  ~/.local/share/applications/post.desktop   its entry among the model's programs

The harness keeps the two sides in step over the ssh route it already has (`Posting`):
  - at every step and while the model waits (`_post_sync`, the main thread): a message the owner sends
    (the outside mailbox, harness/mailbox.py, unchanged for the owner) is listed in ~/Post/inbox
    by a file with none of its text, and only then taken in: archived as a message from the owner, hidden until
    it is read (as read_mail's are until shown), and entered in the HOST RECORD (the store's
    post_delivered: its name, item, sha256 and time). Not while the model's context is in its last stage
    (`held_now`): a message sent then waits outside and is listed at the first step of the next.
    A text file the model puts in ~/Post/outbox is archived as a message the model sent, put in the outside
    mailbox (the owner's `read` shows it), and moved to ~/Post/sent;
  - all the time the harness runs (`_post_serving`, a thread of its own, started by `run`): one
    command on the model's machine looks in ~/Post/requests four times a second; a request found is
    checked against the host record alone and answered with the text from the archive (and the
    message's pictures), and at that moment, by the harness's own act, the message is recorded
    as read (post_read). A stop at once, the PC switch, an emergency stop or the shutdown's
    first act ends that command at once (a gentle stop lets it answer until the shutdown, as it
    lets the model's running shell call finish); nothing waits for it. The pictures of a message are
    written after its text, a few pieces a pass, and kept owed in the store until they are.

What it trusts: nothing the model writes can come back to the model as a message that arrived. Everything
the harness shows or counts (the count of those not read, what a new context carries,
the archive's label) comes from the host record alone. A request's name and contents are
untrusted: a request is read only as a name of the form of a listed message, at most
REQUEST_BYTES bytes, at most MAX_REQUESTS at a time; one that names nothing in the host record is
answered with nothing, and nothing of it is ever shown to the model. While ~/Post or a folder in it
is a link, nothing is put in or taken from it. A file in ~/Post/outbox is taken as the model's words
(at most read_cap_chars characters of UTF-8 text, an ordinary file directly there, not a link,
no dot name; anything else is not sent, and that is recorded)."""
from __future__ import annotations

import base64
import hashlib
import inspect
import json
import re
import secrets
import shlex
import threading
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

from . import archive as A
from . import file_carrier, mail_files, mailbox
from .control import host_log
from .guest_files import GuestCalledOff, GuestRefused, GuestUnavailable
from .text import shown_moment, zone_mark
from .world.shell import COMMAND_LINE_MAX, Cancelled, MachineUnreachable, Shell, line_units

TIMEOUT = 20.0
SYNC_SECONDS = 30
SETTLE_SECONDS = 2
SETTLE_LOOKS = 3
MAX_FILES = 5
OUTBOX_LOOKED = 1_000
REFUSED_MAX = 2 * OUTBOX_LOOKED
READ_SECONDS = 2
READ_TRIES = 3
STUCK_SECONDS = 300
MOVE_BATCH = 100
MAX_SUFFIX = 999
MOVE_TRIES = 3
TEXT_CONTROLS = {"\t", "\n", "\r"}





NAME_SHAPE = (r"[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{2}-[0-9]{2}-[0-9]{2}_UTC([+-][0-9]{1,2}(:[0-9]{2})?)?"
              r"(_[1-9][0-9]{0,2})?\.txt")
_NAME = re.compile(NAME_SHAPE)

SET_UP = "post_set_up"
SETTING_UP = "post_setting_up"
TAKEN = "post_taken"
REFUSED = "post_refused"
FAILING = "post_failing"
PUTTING = "post_putting"
OWED = "post_owed"
ANNOUNCED = "post_arrival_announced"
NOT_FOLDER = "post_not_folder"
BEFORE = "post_outbox_before"
BEFORE_FILES = "post_outbox_at_setup"
PUT_FAILED = "post_put_failed"
UNREADABLE = "post_unreadable"
STUCK_TRIED = "post_stuck_tried"
PICTURES_OWED = "post_pictures_owed"


DESCRIBED = "post_described"



SWITCH = "post_switch"



SERVE_SECONDS = 30
SERVE_SLICE = "0.25"
SERVE_PAUSE = 1.0
SERVE_RETRY = 5.0
REQUEST_BYTES = 80
MAX_REQUESTS = 4
ANSWER_WAIT = 10
ANSWER_LATER = 30
ANSWER_CHUNK = 20_000

PICTURE_CHUNK = ANSWER_CHUNK
PICTURE_STEPS = 3

PICTURE_RETRY = 30.0
PICTURE_AGAIN = 3
PICTURE_SHAS_KEPT = 64
STUCK_RETRY = SERVE_RETRY



FLIP_QUIET = 300.0

REQUEST_ID = r"[0-9a-f]{16}"
_REQUEST_ID = re.compile(REQUEST_ID)

ENTRY_SHAPE = NAME_SHAPE[:-len(r"\.txt")]
_ENTRY = re.compile(ENTRY_SHAPE)
assert NAME_SHAPE.endswith(r"\.txt")


def entry_of(name: str) -> str:
    """The name a message is listed under in ~/Post/inbox: its host name without ".txt"."""
    return name[:-len(".txt")] if name.endswith(".txt") else name




UNREAD_LINE = "Not read yet. To read it: ~/.local/bin/post read {n}\n"





_LISTED = """\
Each one is listed in ~/Post/inbox as a file named by the time it was sent, as \
2026-12-14_05-30-12_UTC-6, with _2, _3 and so on added when that name is taken. Until the \
message is fetched, its file holds one line: the command that fetches it, with its number at \
that time. After that the file is empty."""
_LISTED_BEFORE = """\
Each one is listed in ~/Post/inbox as an empty file named by the time it was sent, as \
2026-12-14_05-30-12_UTC-6, with _2, _3 and so on added when that name is taken."""

README = """\
Post

The messages that come from outside this machine are kept outside it until post read fetches \
them. {listed}

post read N asks for the text of message N by putting a request in ~/Post/requests. The text \
comes back from outside this machine, with the pictures that came with it; it is shown, kept \
in ~/Post/read, and the message is recorded outside this machine as fetched. While the harness runs, a \
command of its own on this machine looks in ~/Post/requests four times a second. No answer \
comes while the harness is stopped{hold} When no answer comes within {wait} \
seconds, post says so and the request lapses; an answer that comes later is kept in ~/Post/read \
the next time post runs.

A text file of at most {max_chars} characters put in ~/Post/outbox is sent out of this \
machine, to where the messages listed in ~/Post/inbox come from, then moved to ~/Post/sent. It \
is sent once it has not changed for {settle} seconds; of the files there, the {looked} changed \
last are looked at. A file that is longer, or is not text (not UTF-8, or with control \
characters other than tab, new line and carriage return), or whose name is not UTF-8, is not \
sent and stays in ~/Post/outbox. A file that is empty, is a link, or whose name starts with a \
dot, is left alone, and so is one that was there before ~/Post was set up, until it is changed (a \
touch is a change). Nothing is put in or taken from ~/Post, or a folder in it, while it is a \
link.

The program post (~/.local/bin/post):
  post              lists the messages: each with its number, time sent, and fetched (its text \
is in ~/Post/read) or new
  post read N       fetches message N, shows it and keeps it in ~/Post/read
  post send TEXT    puts TEXT in ~/Post/outbox as a new file; with no TEXT, it takes the text from standard input
"""


README_CROSSING = (" A request made by a command of the reply that takes the context to that size is "
                   "still answered.")

PROGRAM = r"""#!/bin/bash
# post: the messages in ~/Post (~/Post/README says how it works).
#   post            lists the messages
#   post read N     fetches message N, shows it and keeps it in ~/Post/read
#   post send TEXT  puts TEXT in ~/Post/outbox as a new file (with no TEXT, the text is read
#                   from standard input)

dir="$HOME/Post"
inbox="$dir/inbox"
outbox="$dir/outbox"
requests="$dir/requests"
kept="$dir/read"
max=__MAX__
# Seconds a request waits to be taken up, then for its answer to be whole.
wait=__WAIT__
later=__LATER__
# The zone the names in ~/Post/inbox are in (as TZ takes it).
zone='__ZONE__'
# The names messages are listed under in ~/Post/inbox (2026-12-14_05-30-12_UTC-6, with _2, _3
# ... where that name was taken), as an extended regular expression.
shape='__SHAPE__'

# The messages: the names in ~/Post/inbox of the shape above, in order.
messages() {
    local f name
    for f in "$inbox"/*; do
        name="${f##*/}"
        [[ $name =~ ^$shape$ ]] && printf '%s\n' "$name"
    done | LC_ALL=C sort
}

# The time a message was sent, from its name (2026-12-14_05-30-12_UTC-6).
sent() {
    [[ $1 =~ ^([0-9]{4}-[0-9]{2}-[0-9]{2})_([0-9]{2})-([0-9]{2})-[0-9]{2}_(UTC[^_]*)(_[0-9]+)?$ ]]
    printf '%s %s:%s %s\n' "${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}" "${BASH_REMATCH[3]}" "${BASH_REMATCH[4]}"
}

list() {
    local names name n=0 state
    mapfile -t names < <(messages)
    if [ ${#names[@]} -eq 0 ]; then
        echo "no messages in ~/Post/inbox"
        return 0
    fi
    for name in "${names[@]}"; do
        n=$((n + 1))
        if [ -f "$kept/$name.txt" ]; then state="fetched"; else state="new"; fi
        printf '%d  %s  %s\n' "$n" "$(sent "$name")" "$state"
    done
}

# Answers that came after post had stopped waiting for them (their request marked .lapsed): kept
# in ~/Post/read as any answer is; and answers with nothing, let go.
collect() {
    local a id name
    [ -d "$requests" ] || return 0
    for a in "$requests"/*.answer; do
        [ -f "$a" ] && [ -f "${a%.answer}.lapsed" ] || continue
        id="${a%.answer}"
        name=$(head -c 80 -- "$id.lapsed" | head -n 1)
        if [[ $name =~ ^$shape$ ]] && mkdir -p -- "$kept"; then
            mv -f -T -- "$a" "$kept/$name.txt" && rm -f -- "$id.lapsed" "$id.pictures"
        fi
    done
    for a in "$requests"/*.none; do
        [ -f "$a" ] && [ -f "${a%.none}.lapsed" ] || continue
        rm -f -- "$a" "${a%.none}.lapsed"
    done
}

# Wait, at most $2 seconds, until $1.answer or $1.none is there.
answered() {
    local k
    for ((k = 0; k < $2 * 5; k++)); do
        if [ -f "$1.answer" ] || [ -f "$1.none" ]; then return 0; fi
        sleep 0.2
    done
    [ -f "$1.answer" ] || [ -f "$1.none" ]
}

show() {
    local names name arg id a k p n
    mapfile -t names < <(messages)
    if ! [[ $1 =~ ^[1-9][0-9]{0,5}$ ]] || [ "$1" -gt ${#names[@]} ]; then
        if [[ $1 =~ ^[0-9A-Za-z._+-]{1,30}$ ]]; then
            arg="$1"
        else
            arg=$(printf '%q' "${1:0:30}")
            [ ${#1} -gt 30 ] && arg+="..."
        fi
        case ${#names[@]} in
            0) echo "post: there is no message $arg; there are no messages" >&2 ;;
            1) echo "post: there is no message $arg; there is 1 message" >&2 ;;
            *) echo "post: there is no message $arg; there are ${#names[@]} messages" >&2 ;;
        esac
        return 1
    fi
    name="${names[$1 - 1]}"
    mkdir -p -- "$requests" "$kept" || return 1
    id=$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')
    if ! [[ $id =~ ^[0-9a-f]{16}$ ]]; then
        echo "post: no request could be made" >&2
        return 1
    fi
    a="$requests/$id"
    printf '%s\n' "$name" > "$requests/.$id.part" && mv -T -- "$requests/.$id.part" "$a.request" || return 1
    if ! answered "$a" "$wait"; then
        if rm -- "$a.request" 2>/dev/null; then
            echo "post: no answer came within $wait seconds" >&2
            return 1
        fi
        # (taken up just as the wait ended: its answer is on its way)
        if ! answered "$a" "$later"; then
            # (an answer that comes after this is kept in ~/Post/read by the next post: collect)
            mv -f -T -- "$a.taken" "$a.lapsed" 2>/dev/null
            echo "post: no answer came within $((wait + later)) seconds" >&2
            return 1
        fi
    fi
    if [ -f "$a.none" ]; then
        rm -f -- "$a.none" "$a.taken"
        echo "post: no message came from outside this machine as $name; nothing was fetched" >&2
        return 1
    fi
    mv -f -T -- "$a.answer" "$kept/$name.txt" || return 1
    rm -f -- "$a.taken"
    echo "message $1, sent $(sent "$name")"
    echo
    cat -- "$kept/$name.txt"
    [ -n "$(tail -c 1 -- "$kept/$name.txt")" ] && echo
    if [ -f "$a.pictures" ]; then
        while read -r k p n; do
            [[ $k =~ ^[1-4]$ && $p =~ ^(png|jpg)$ && $n =~ ^[0-9]{1,9}$ ]] && \
                echo "picture: ~/Post/read/$name.picture-$k.$p, $n bytes; the harness writes it there after this text, while it runs"
        done < "$a.pictures"
        rm -f -- "$a.pictures"
    fi
    return 0
}

# The offset from UTC as the names in ~/Post/inbox have it (UTC, UTC-6, UTC+5:30), from
# date's +%z (-0600).
mark() {
    local s="${1:0:1}" h=$((10#${1:1:2})) m="${1:3:2}"
    if [ "$h" -eq 0 ] && [ "$m" = 00 ]; then
        echo UTC
    elif [ "$m" = 00 ]; then
        echo "UTC$s$h"
    else
        echo "UTC$s$h:$m"
    fi
}

send() {
    local text name stem stamp z chars k=2
    if [ $# -gt 0 ]; then
        text="$*"
    else
        text=$(cat; printf x)
        text="${text%x}"
    fi
    if [ -z "${text//[[:space:]]/}" ]; then
        echo "post: nothing was sent: the text is empty" >&2
        return 1
    fi
    # (characters of UTF-8 text, whatever the locale: every byte but those that continue one)
    chars=$(printf '%s' "$text" | LC_ALL=C tr -d '\200-\277' | wc -c)
    if [ "$chars" -gt "$max" ]; then
        echo "post: nothing was sent: the text is $chars characters; at most $max are sent" >&2
        return 1
    fi
    if printf '%s' "$text" | LC_ALL=C tr -d '\t\n\r' | LC_ALL=C grep -q -e '[[:cntrl:]]' -e $'\xc2[\x80-\x9f]'; then
        echo "post: nothing was sent: the text has control characters other than tab, new line and carriage return" >&2
        return 1
    fi
    if command -v iconv > /dev/null && ! printf '%s' "$text" | iconv -f UTF-8 -t UTF-8 > /dev/null 2>&1; then
        echo "post: nothing was sent: the text is not UTF-8 text" >&2
        return 1
    fi
    mkdir -p -- "$outbox" || return 1
    read -r stamp z < <(TZ="$zone" date '+%Y-%m-%d_%H-%M-%S %z')
    stem="${stamp}_$(mark "$z")"
    name="$stem.txt"
    while [ -e "$outbox/$name" ]; do
        name="${stem}_$k.txt"
        k=$((k + 1))
    done
    printf '%s' "$text" > "$outbox/.$name.part" && mv -n -- "$outbox/.$name.part" "$outbox/$name" || return 1
    echo "put in ~/Post/outbox as $name"
}

usage() {
    echo "usage:" >&2
    echo "  post            lists the messages" >&2
    echo "  post read N     fetches message N, shows it and keeps it in ~/Post/read" >&2
    echo "  post send TEXT  puts TEXT in ~/Post/outbox as a new file; with no TEXT, the text is read from standard input" >&2
    exit 2
}

case "$1" in
    "") collect; list ;;
    read) [ $# -ge 2 ] || usage; collect; show "$2" ;;
    send) shift; send "$@" ;;
    *) usage ;;
esac
"""



_SEND_FILES = (
    ("""#                   from standard input)
""", """#                   from standard input)
#   post send -f FILE ... [TEXT]  the same, with files
"""),
    ("""    local name stem stamp z chars k=2
""", """    local name stem stamp z chars=0 k=2 f files=()
    while [ "$1" = -f ]; do
        [ $# -ge 2 ] || usage
        case "$2" in /*) f="$2" ;; *) f="$PWD/$2" ;; esac
        if [ ! -f "$f" ] || [ ! -r "$f" ]; then
            printf 'post: nothing was sent: there is no file %q that can be read\\n' "$2" >&2
            return 1
        fi
        files+=("$f")
        shift 2
    done
    if [ ${#files[@]} -gt __FILES__ ]; then
        echo "post: nothing was sent: at most __FILES__ files go with one message" >&2
        return 1
    fi
"""),
    ("""    trap 'rm -f -- "$tmp"' EXIT
""", """    trap 'rm -rf -- "$tmp" "$tmp.files"' EXIT
"""),
    ("""        printf '%s' "$*" > "$tmp" || return 1
    else
""", """        printf '%s' "$*" > "$tmp" || return 1
    elif [ ${#files[@]} -gt 0 ]; then
        echo > "$tmp" || return 1
    else
"""),
    ("""    elif [ $? -eq 1 ]; then
        echo "post: nothing was sent: the text is empty" >&2
""", """    elif [ $? -eq 1 ]; then
        [ ${#files[@]} -eq 0 ] &&
        echo "post: nothing was sent: the text is empty" >&2 &&
"""),
    ("""    read -r stamp z < <(TZ="$zone" date '+%Y-%m-%d_%H-%M-%S %z') || return 1
    stem=""", """    if [ ${#files[@]} -gt 0 ]; then
        mkdir -- "$tmp.files" || return 1
        for f in "${files[@]}"; do
            if [ -e "$tmp.files/${f##*/}" ] || ! cp -- "$f" "$tmp.files/"; then
                printf 'post: nothing was sent: %q could not be added\\n' "$f" >&2
                return 1
            fi
        done
    fi
    read -r stamp z < <(TZ="$zone" date '+%Y-%m-%d_%H-%M-%S %z') || return 1
    stem="""),
    ("""    echo "put in ~/Post/outbox as $name"
""", """    if [ ${#files[@]} -gt 0 ] && ! mv -n -T -- "$tmp.files" "$name.files"; then
        rm -f -- "$name"
        return 1
    fi
    echo "put in ~/Post/outbox as $name"
"""),
    ("""    echo "  post send TEXT  puts TEXT in ~/Post/outbox as a new file; with no TEXT, the text is read from standard input" >&2
""", """    echo "  post send TEXT  puts TEXT in ~/Post/outbox as a new file; with no TEXT, the text is read from standard input" >&2
    echo "  post send -f FILE [-f FILE ...] [TEXT]  the same, with files" >&2
"""),
)
README_FILES = """\
  post send -f FILE [-f FILE ...] [TEXT]   sends files, with TEXT or without: of any kind, at \
most {most} with one message, each at most 2 GB. They are copied into ~/Post/outbox and leave it once they are sent
"""


_SAFE_SEND = r"""send() {
    local name stem stamp z chars k=2
    [ ! -L "$dir" ] && [ ! -L "$outbox" ] && mkdir -p -- "$outbox" && cd -P "$outbox" || return 1
    tmp=$(mktemp .post.XXXXXXXXXX) || return 1
    trap 'rm -f -- "$tmp"' EXIT
    set -o pipefail
    if [ $# -gt 0 ]; then
        printf '%s' "$*" > "$tmp" || return 1
    else
        cat > "$tmp" || {
            echo "post: nothing was sent: the input could not be saved" >&2
            return 1
        }
    fi
    if ! iconv -f UTF-8 -t UTF-32LE < "$tmp" > /dev/null 2>&1; then
        echo "post: nothing was sent: the text could not be read as UTF-8" >&2
        return 1
    fi
    LC_ALL=C tr -d '\t\n\r' < "$tmp" |
        LC_ALL=C grep -a -e '[[:cntrl:]]' -e $'\xc2[\x80-\x9f]' > /dev/null
    case "${PIPESTATUS[*]}" in
        "0 1") ;;
        "0 0")
            echo "post: nothing was sent: the text has control characters other than tab," \
                "new line and carriage return" >&2
            return 1 ;;
        *) return 1 ;;
    esac
    if grep -a '[^[:space:]]' "$tmp" > /dev/null; then
        chars=$(LC_ALL=C tr -d '\200-\277' < "$tmp" | wc -c) || return 1
    elif [ $? -eq 1 ]; then
        echo "post: nothing was sent: the text is empty" >&2
        return 1
    else
        return 1
    fi
    if [ "$chars" -gt "$max" ]; then
        echo "post: nothing was sent: the text is $chars characters; at most $max are sent" >&2
        return 1
    fi
    read -r stamp z < <(TZ="$zone" date '+%Y-%m-%d_%H-%M-%S %z') || return 1
    stem="${stamp}_$(mark "$z")"
    name="$stem.txt"
    until ln -T -- "$tmp" "$name" 2>/dev/null; do
        [ -e "$name" ] || [ -L "$name" ] || {
            echo "post: nothing was sent: the outbox file could not be created" >&2
            return 1
        }
        name="${stem}_$k.txt"
        k=$((k + 1))
    done
    echo "put in ~/Post/outbox as $name"
}
"""




_LOCK_REQUEST = r"""    printf '%s\n' "$name" > "$requests/.$id.part" || return 1
    if command -v flock >/dev/null && exec 9<"$requests/.$id.part" &&
       flock -n 9 && ln -T -- "$requests/.$id.part" "$a.waiting"; then
        watch="$a"
        trap 'if [ ! -e "$watch.taken" ] && [ ! -e "$watch.request" ]; then
                  rm -f -- "$watch.waiting"
              fi' EXIT
    fi
    mv -T -- "$requests/.$id.part" "$a.request" || return 1"""


_RECOVER = r"""    local w
    for w in "$requests"/*.waiting; do
        id="${w%.waiting}"
        [[ ${id##*/} =~ ^[0-9a-f]{16}$ ]] || continue
        [ -f "$w" ] && [ ! -L "$w" ] && [ ! -L "$id.taken" ] || continue
        [ "$w" -ef "$id.taken" ] || continue
        [ -f "$id.answer" ] || [ -f "$id.none" ] || continue
        (
            flock -n 9 && [ "$w" -ef "$id.taken" ] &&
            mv -n -T -- "$id.taken" "$id.lapsed" &&
            [ "$w" -ef "$id.lapsed" ] && rm -f -- "$w"
        ) 9<"$w"
    done
"""


DESKTOP = """\
[Desktop Entry]
Type=Application
Name=Post
Comment=Lists, fetches and sends the messages in ~/Post
Exec=bash -lc "post; exec bash"
Terminal=true
Categories=Utility;
"""


def readme(
    max_chars: int,
    gate: int = 105_000,
    crossing: bool = False,
    *,
    quiet: bool = False,
    listed: str = _LISTED,
    send_files: bool = False,
) -> str:
    """~/Post/README: `gate`, the size from which a context is in its last stage
    (Settings.handover_gate_tokens); `crossing`: Settings.gate_after_crossing; `listed`: how it
    says a message is listed (_LISTED_BEFORE: the README of a life begun before); `send_files`:
    `post send` takes files."""
    hold = "."
    if not quiet:
        hold = (
            f", nor from the time a context holds {gate:,} tokens until the "
            "next context begins; nothing new is listed then either."
        )
        if crossing:
            hold += README_CROSSING
    return README.format(
        listed=listed,
        max_chars=f"{max_chars:,}",
        settle=SETTLE_SECONDS,
        hold=hold,
        looked=f"{OUTBOX_LOOKED:,}",
        wait=ANSWER_WAIT,
    ) + (README_FILES.format(most=mail_files.MAX_OUT) if send_files else "")





LIST_READ_LINE = "the texts of messages shown by post read are kept in ~/Post/read"

_SAYS_READ = (("    local names name n=0 state\n", "    local names name n=0 state fetched=0\n"),
              ('then state="fetched"; else', 'then state="fetched"; fetched=1; else'),
              ("\"$state\"\n    done\n}\n",
               "\"$state\"\n    done\n"
               f"    if [ $fetched -eq 1 ]; then echo \"{LIST_READ_LINE}\" >&2; fi\n}}\n"))


def program(
    max_chars: int, zone: str = "UTC0", says_read: bool = False, *, safe_send: bool = True,
    send_files: bool = False,
) -> str:
    """The program, with the most characters it sends and the zone (a POSIX TZ string,
    posix_zone) in which `post send` names its files, as the names in ~/Post/inbox are.
    `says_read` (Settings.post_list_says_read): its list ends with LIST_READ_LINE when a message
    in it was fetched. Without safe_send it has the original commands. `send_files`: `post send`
    takes files too."""
    text = (PROGRAM.replace("__MAX__", str(max_chars)).replace("__ZONE__", zone)
            .replace("__SHAPE__", ENTRY_SHAPE).replace("__WAIT__", str(ANSWER_WAIT))
            .replace("__LATER__", str(ANSWER_LATER)))
    if safe_send:
        start = text.index(r"""    printf '%s\n' "$name" > "$requests/.$id.part" """)
        text = text[:start] + _LOCK_REQUEST + text[text.index("\n", start) :]
        start = text.index('    for a in "$requests"/*.answer;')
        text = text[:start] + _RECOVER + text[start:]
        text = text[: text.index("send() {")] + _SAFE_SEND + text[text.index("\nusage() {") :]
    for old, new in (*(_SAYS_READ if says_read else ()), *(_SEND_FILES if send_files else ())):
        if text.count(old) != 1:
            raise ValueError(f"the program is not as `says_read` or `send_files` expects: {old!r}")
        text = text.replace(old, new.replace("__FILES__", str(mail_files.MAX_OUT)))
    return text





def count_line(unread: int) -> Optional[str]:
    """How many messages are not read, whenever they arrived."""
    return f"post: {unread:,} unread message{'' if unread == 1 else 's'}" if unread else None




OPENING_HELP = ". ~/.local/bin/post lists them, ~/.local/bin/post read N shows one."


def notice_text(
    s,
    store,
    ctx: int,
    carry: dict | None = None,
    *,
    with_results: bool = False,
    starting: bool = False,
) -> tuple[str | None, dict]:
    """Build a Post notice before taking OWED, in the transaction saving the message.
    `starting`: for the line a context begins with."""
    if not s.post_program:
        return None, {}
    once = s.post_notice and s.post_arrival_once
    carry = carry or {}

    arrivals = carry.get("post_arrivals", 0) + pending_arrivals(store)
    opening = once and (starting or carry.get("post_opening", False))

    if (once or with_results) and not (arrivals or opening):
        return None, {}
    count = len(unread_names(store))
    if not count:
        return None, {}
    commands = (
        s.post_setup == "first_message"
        and s.post_notice
        and s.post_first_message_help

        and (once or store.get(DESCRIBED) == [ctx, "none"])
    )
    meta = {"inbox_new": count}
    if once:
        first = not store.get(ANNOUNCED)
        if first:
            store.set(ANNOUNCED, True)
        commands = carry.get("post_commands", False) or (commands and first)
        meta.update(post_arrivals=arrivals, post_commands=commands)
        if opening:
            meta["post_opening"] = True
    line = count_line(count)
    if commands:
        line = (
            f"{line}\nIn the shell, `~/.local/bin/post` lists messages by number. "
            "`~/.local/bin/post read N` shows message number N. "
            "`~/.local/bin/post send 'TEXT'` puts a reply in ~/Post/outbox for delivery."
        )
    elif opening:
        line += OPENING_HELP
    mailbox.note_told(store)
    return line, meta






NOTES_EACH = 3
NOTES_NOT_SENT = "{n} files in ~/Post/outbox were not sent: {why}; the first are {names}"
NOTES_NOT_POSTED = ("{n} messages taken from ~/Post/outbox could not be sent on; they were not "
                    "sent, and they stay there; the first are {names}")

WHY_NOT_TEXT = "it is not text"
WHY_NAME = "its name is not UTF-8 text"
WHY_UNREAD = "it could not be read"
WHY_FILE = "a file with it could not be sent"
WHY_BEFORE = "it was there before ~/Post was set up"
WHY_MAYBE = "it may have been there before ~/Post was set up"
_WHY_MANY = {
    WHY_NOT_TEXT: "they are not text",
    WHY_NAME: "their names are not UTF-8 text",
    WHY_UNREAD: "they could not be read",
    WHY_BEFORE: "they were there before ~/Post was set up",
    WHY_MAYBE: "they may have been there before ~/Post was set up",
}

_KINDS = ("refused", "notposted")

_PLAIN_NAME = re.compile(r"[A-Za-z0-9_.+:=,-]{1,120}")
NAME_SHOWN = 120
NAME_BEGINNING = 60


def in_outbox(name: str) -> str:
    """A file of ~/Post/outbox by its name as said (said_name): its path, or, for a name said
    by its length and beginning, the file in ~/Post/outbox with that name."""
    if name.startswith("a name of "):
        return f"the file in ~/Post/outbox with {name}"
    return f"~/Post/outbox/{name}"


def said_name(name: str) -> str:
    """A file name found on the model's machine as a line of the harness says it: as it is when it is
    plain (printable ASCII letters, digits and . _ + : = , -), else written as JSON (in
    quotation marks) with every character outside printable ASCII escaped (\\uXXXX), cut to
    120 characters: no name of the model's can hold a line break, a direction mark or any other
    character that is not seen as itself."""
    if _PLAIN_NAME.fullmatch(name):
        return name
    if len(name) > NAME_SHOWN:
        return (f"a name of {len(name):,} characters beginning "
                f"{_quoted(name[:NAME_BEGINNING])}")
    return _quoted(name)


def said_raw(raw: bytes) -> str:
    """said_name of a name as the model's machine gives it, in bytes: one that is not UTF-8 is written
    as JSON, its other bytes as \\xNN."""
    try:
        return said_name(raw.decode("utf-8"))
    except UnicodeDecodeError:
        shown = raw.decode("utf-8", "backslashreplace")
        if len(raw) > NAME_SHOWN:
            return (f"a name of {len(raw):,} bytes beginning "
                    f"{_quoted(shown[:NAME_BEGINNING])}")
        return _quoted(shown)


def _quoted(text: str) -> str:
    """`text` in quotation marks, as JSON, with every character outside printable ASCII escaped
    (\\uXXXX; DEL too, which JSON leaves as it is)."""
    return json.dumps(text, ensure_ascii=True).replace("\x7f", "\\u007f")


OUTPUT_SHOWN = 300


def said_output(text: str) -> str:
    """What came back from the model's machine (a command's output, ssh's own words) as a line of the
    harness says it: its last OUTPUT_SHOWN characters, in quotation marks, every character outside
    printable ASCII escaped (`_quoted`): nothing of it can break a line, act on a terminal, or
    begin a line that passes for one of the harness's own."""
    text = text.strip()
    return _quoted(text[-OUTPUT_SHOWN:]) if text else "no output"


def said_why(e: BaseException) -> str:
    """Why something failed, for the host log: a PostUnavailable's own words (said_output
    already holds anything from the model's machine), any other error with every character outside
    printable ASCII escaped, as said_output does."""
    if isinstance(e, PostUnavailable):
        return str(e)
    return _printable(f"{type(e).__name__}: {e}")


def _printable(text: str) -> str:
    """`text` with every character outside printable ASCII written as an escape."""
    return "".join(c if " " <= c <= "~" else _quoted(c)[1:-1] for c in text)


def note_lines(kind: str, n: int, first: list) -> list[str]:
    """The lines that say `n` notes of one kind (`first`: the first NOTES_EACH of them, each
    [name as said, item]): one by one up to NOTES_EACH, else one line with the count. Kinds:
    "notposted", and "refused:<why>"."""
    if n <= NOTES_EACH:
        out = []
        for name, extra in first[:n]:
            if kind == "notposted":
                out.append(NOT_POSTED.format(item=extra, path=in_outbox(name)))
            else:
                out.append(NOT_SENT.format(path=in_outbox(name), why=kind.split(":", 1)[1]))
        return out
    names = ", ".join(name for name, _ in first[:NOTES_EACH])
    count = f"{n:,}"
    if kind == "notposted":
        return [NOTES_NOT_POSTED.format(n=count, names=names)]
    why = kind.split(":", 1)[1]
    return [NOTES_NOT_SENT.format(n=count, why=_WHY_MANY.get(why, why.replace(
        "it is more than", "they are more than")), names=names)]


def _kind_order(kind: str) -> int:
    return _KINDS.index(kind.split(":", 1)[0])


def inbox_name(host_name: str, tz: str, now: Optional[float] = None) -> str:
    """The name in ~/Post/inbox of a message in the outside mailbox (named by the moment it was
    sent: mailbox._claim_name), as the model is shown times: 2026-12-14_05-30-12_UTC-6.txt. A file
    there not named that way (put there by hand) is named by `now`, the moment the harness
    takes it in."""
    stem = host_name.rsplit(".", 1)[0]
    try:
        ts = datetime.strptime(stem, "%Y%m%dT%H%M%S%fZ").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        if now is None:
            raise
        ts = now
    shown = shown_moment(ts, tz)
    return f"{shown:%Y-%m-%d_%H-%M-%S}_{zone_mark(shown)}.txt"


def posix_zone(tz: str, now: float) -> str:
    """The zone times are shown in (Settings.shown_timezone) as a POSIX TZ string, so that
    `post send` on the model's machine names its files as the names in ~/Post/inbox are (with
    zone_mark's offset): the offsets of the year of `now`, read from the zone's own rules
    (each change found to the minute), its two changes as rules of the form Mm.w.d."""
    year = shown_moment(now, tz).year
    begin = datetime(year, 1, 1, tzinfo=timezone.utc).timestamp()
    end = datetime(year + 1, 1, 1, tzinfo=timezone.utc).timestamp()

    def off(ts: float) -> int:
        return round(shown_moment(ts, tz).utcoffset().total_seconds() / 60)

    changes = []
    was, at = off(begin), begin
    while at < end:
        nxt = at + 3600
        if off(nxt) != was:
            lo, hi = at, nxt
            while hi - lo > 60:
                mid = lo + (hi - lo) // 120 * 60
                if off(mid) == was:
                    lo = mid
                else:
                    hi = mid
            changes.append((hi, was, off(nxt)))
            was = off(nxt)
        at = nxt

    def name(minutes: int) -> str:
        h, m = divmod(abs(minutes), 60)
        return f"<{'+' if minutes >= 0 else '-'}{h:02d}" + (f"{m:02d}" if m else "") + ">"

    def west(minutes: int) -> str:
        h, m = divmod(abs(minutes), 60)
        return ("-" if minutes > 0 else "") + f"{h}" + (f":{m:02d}" if m else "")

    if len(changes) != 2:
        return f"{name(off(now))}{west(off(now))}"
    std = min(changes[0][1], changes[0][2])
    dst = max(changes[0][1], changes[0][2])

    def rule(ts: float, before: int) -> str:
        local = datetime.fromtimestamp(ts, timezone.utc) + timedelta(minutes=before)
        week = 5 if (local + timedelta(days=7)).month != local.month else (local.day - 1) // 7 + 1
        return (f"M{local.month}.{week}.{(local.weekday() + 1) % 7}/{local.hour}"
                + (f":{local.minute:02d}" if local.minute else ""))

    into = next(c for c in changes if c[2] == dst)
    out_of = next(c for c in changes if c[2] == std)
    return (f"{name(std)}{west(std)}{name(dst)}{west(dst)},{rule(into[0], std)},"
            f"{rule(out_of[0], dst)}")




class PostUnavailable(Exception):
    """A command of the post program's sync did not go through (the model's machine not reached, the
    command failed there, or what came back was not of the form asked for). Nothing of it was
    taken in; the sync is tried again later."""


class PostCalledOff(PostUnavailable):
    """A command of the sync was ended part way, or not begun, for a stop of any kind, the PC
    switch or an emergency stop: nothing of it was taken in; the next sync does it again."""


class PostUnreachable(PostUnavailable):
    """The model's machine was not reached: nothing of the sync can go through now."""


class PostNotFolder(PostUnavailable):
    """At the set-up, ~/Post or a folder of the door (in it, or ~/.local's) is not a folder: a
    file of the model's, or a link to no folder. Nothing is made; tried again at each sync."""

    def __init__(self, which: list[str]):
        super().__init__(", ".join(which))
        self.which = which


class PostLinked(PostUnavailable):
    """~/Post, or a folder in it, is a link: nothing is put in or taken from it."""

    def __init__(self, which: list[str]):
        super().__init__(", ".join(which))
        self.which = which


@dataclass(frozen=True)
class OutFile:
    """A file in ~/Post/outbox as one look listed it: its name as the model's machine gives it
    (`raw`, bytes), that name as text (None when it is not UTF-8), its size and the time it
    last changed (both None when what the listing said of them did not read as a size and a
    time)."""
    raw: bytes
    name: Optional[str]
    size: Optional[int]
    mtime: Optional[int]
    ctime: Optional[int] = None

    mtime_ns: int | None = None
    identity: str | None = None

    def version(self) -> dict:
        """Keep whole seconds for old readers and pruning. Retry old coarse refusals."""
        return {
            "size": self.size,
            "mtime": self.mtime,
            "mtime_ns": self.mtime_ns,
            "ctime": self.ctime,
            "identity": self.identity,
        }

    def matches(self, prior: dict) -> bool:
        return all(prior.get(k) == value for k, value in self.version().items())


@dataclass(frozen=True)
class Body:
    """A file of ~/Post/outbox as it was read: its size and time of change before the read,
    its contents (None when it could not be read whole), and whether the size and the time
    of change after the read were the same."""
    size: int
    mtime: int
    data: Optional[bytes]
    same: bool
    mtime_ns: int
    ctime: int
    identity: str | None = None


@dataclass
class Look:
    """What one look at ~/Post found: facts only (the model's machine's clock, links, the files of
    ~/Post/outbox)."""
    now: Optional[int]
    links: list[str]
    files: list[OutFile]
    complete: bool = True

    cut_short: bool = False


    unnamed: int = 0
    now_ns: int | None = None
    has_outbox: bool = True

    def read_listing(self, payload: str, *, cut: bool) -> None:
        self.cut_short = cut
        self.complete = not cut
        if payload == "-":
            self.has_outbox = False
            return
        records = _decoded(payload).split(b"\0")
        if records.pop() or len(records) > OUTBOX_LOOKED:
            raise _garbled("the look's outbox")
        if len(records) >= OUTBOX_LOOKED:
            self.complete = False
        for record in records:
            f = _out_file(record)
            if f is None:
                self.unnamed += 1
            else:
                self.files.append(f)

    def legacy_cutoff(self, pending: bool) -> int | None:
        """An older pending mark needs a complete first look, including file times."""
        if not pending:
            return None
        if not self.has_outbox or not self.complete or self.cut_short or self.unnamed:
            raise PostUnavailable("the initial outbox listing is incomplete")
        if any(f.ctime is None for f in self.files):
            raise PostUnavailable("the initial outbox listing lacks status times")
        return max((f.ctime for f in self.files), default=None)

    def age_ns(self, f: OutFile) -> int:
        """Time since either recorded change. A future time is not settled."""
        now = self.now_ns if self.now_ns is not None else self.now * NS
        modified = f.mtime_ns if f.mtime_ns is not None else f.mtime * NS
        return now - max(modified, f.ctime if f.ctime is not None else modified)


NS = 1_000_000_000
_BODY_FIELDS = 9
_LINKS = ("Post", "Post/inbox", "Post/outbox", "Post/sent", "Post/requests", "Post/read")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_B64 = re.compile(r"[A-Za-z0-9+/]*={0,2}")
_NUMBER = re.compile(r"[0-9]{1,19}")
_SIGNED = re.compile(r"-?[0-9]{1,19}")
_RECORD_FIELDS = 4
_OUT_FORMAT = r"%T@ %C@ %s:%D:%i %f\0"
_OUT_RECORD = re.compile(
    rb"(-?[0-9]{1,19})(\.[0-9]+)? (-?[0-9]{1,19})(\.[0-9]+)? "
    rb"([0-9]{1,19}):([0-9]{1,20}:[0-9]{1,20}) ([^/\x00]+)",
    re.S,
)


def _nanoseconds(whole: bytes, frac: Optional[bytes]) -> int:
    """A time find gave (seconds, maybe a fraction) in nanoseconds, as `date +%s%N` gives one."""
    from decimal import Decimal
    import math
    return math.floor(Decimal((whole + (frac or b"")).decode("ascii")) * 1_000_000_000)


def _file_times(field: str, mtime: str, ctime: str) -> tuple[int, int, int, str]:
    def parsed(field: str) -> int:
        match = re.fullmatch(rb"(-?[0-9]{1,19})(\.[0-9]+)?", field.encode())
        if match is None:
            raise _garbled("an outbox file time")
        return _nanoseconds(*match.groups())

    size, _, identity = field.partition(":")
    if not re.fullmatch(r"[0-9]{1,20}:[0-9]{1,20}", identity):
        raise _garbled("an outbox file identity")
    return _number(size), parsed(mtime), parsed(ctime), identity


def _out_file(record: bytes) -> OutFile | None:
    match = _OUT_RECORD.fullmatch(record)
    if match is not None:
        raw = match[7]
        size = int(match[5])
        identity = match[6].decode("ascii")
        modified = _nanoseconds(match[1], match[2])
        changed = _nanoseconds(match[3], match[4])
    else:

        pieces = record.split(b" ", 3)
        if len(pieces) != _RECORD_FIELDS:
            return None
        raw = pieces[-1]
        if not raw or b"/" in raw:
            return None
        size = identity = modified = changed = None
    try:
        name = raw.decode("utf-8")
    except UnicodeDecodeError:
        name = None
    seconds = modified // NS if modified is not None else None
    return OutFile(raw, name, size, seconds, changed, modified, identity)


def _setup_files(lines: list[list[str]]) -> dict | None:
    """Only a complete listing is evidence that a name was absent."""
    if not lines or lines[-1][:1] != ["snapshot"]:
        return None
    _, *fields = lines.pop()
    if len(fields) != 1:
        raise _garbled("the setup outbox listing")
    records = _decoded(fields[0]).split(b"\0")
    if records.pop() or len(records) > OUTBOX_LOOKED:
        return None
    complete = len(records) < OUTBOX_LOOKED
    files = {}
    for record in records:
        f = _out_file(record)
        if f is None or f.identity is None:
            complete = False
            continue
        key = _key(f.raw)
        if key in files:
            complete = False
        files[key] = f.version()
    return {"files": files, "complete": complete}


def _held_draft(f: OutFile, moment: int | None, snapshot: dict | None) -> str | None:
    if moment is None or f.ctime is None:
        return None
    if snapshot is not None and f.identity is not None:
        entry = snapshot["files"].get(_key(f.raw))
        if entry is not None:
            if f.matches(entry):
                return WHY_MAYBE if snapshot["retry"] else WHY_BEFORE

            inode = entry["identity"].partition(":")[2]
            remounted = dict(entry, identity=f.identity)
            if f.identity.partition(":")[2] == inode and f.matches(remounted):
                return WHY_MAYBE
        if snapshot["complete"]:
            return None
    return WHY_MAYBE if f.ctime <= moment else None


class _CalledOff:
    """`cancel` for a run (world.shell._run looks at it every tenth of a second): set once
    `stop()` says the sync may not run on."""

    def __init__(self, stop: Callable[[], bool]):
        self.stop = stop

    def is_set(self) -> bool:
        try:
            return bool(self.stop())
        except Exception:
            return True


def _garbled(why: str) -> PostUnavailable:
    return PostUnavailable(f"what came back from the model's machine was not of the form asked for "
                           f"({why}); nothing of it was used")


def _number(field: str, signed: bool = False) -> int:
    """A number the model's machine gave (a time of change before 1970 is below 0: `signed`)."""
    if not (_SIGNED if signed else _NUMBER).fullmatch(field):
        raise _garbled(f"not a number: {_quoted(field[:40])}")
    return int(field)


def _decoded(field: str) -> bytes:
    """A field sent base64-encoded, behind an "x" (so that it is never empty)."""
    if not field.startswith("x") or not _B64.fullmatch(field[1:]):
        raise _garbled("not base64")
    try:
        return base64.b64decode(field[1:], validate=True)
    except ValueError as e:
        raise _garbled(f"not base64: {e}") from None


def _frame_head(marker: str) -> str:
    """What every command the harness runs for the post program begins with: no error output
    (nothing the model's files can make bash print joins what is read back), a function `e` that
    writes one line of what comes back, behind `marker` (random, made on this PC for that one
    command), and `finish`, which ends it with the count of those lines."""
    return ("exec 2>/dev/null; "
            f"M_={marker}; count_=0; "
            "e() { count_=$((count_ + 1)); printf '%s %s\\n' \"$M_\" \"$*\"; }; "
            "finish() { printf '%s end %s\\n' \"$M_\" \"$count_\"; exit 0; }; "
            "printf '%s begin\\n' \"$M_\"; ")


def _held_functions() -> str:
    """For the file of a message, in bash: `held FILE` sets $held to the number its line has, 0
    when it is empty, and fails for anything else (the model's own: never written to);
    `hold FILE OLD NEW` gives it NEW in place of OLD, if it still holds that."""
    head, end = UNREAD_LINE.rstrip("\n").split("{n}")
    return (
        f"h_={shlex.quote(head)}; l_={shlex.quote(end)}$'\\n'; "
        'held() { held=; [ -f "$1" ] && [ ! -L "$1" ] && [ -w "$1" ] || return 1; '
        'local c=; IFS= read -r -N 200 c < "$1"; [ "$(stat -c %s -- "$1")" = ${#c} ] || return 1; '
        '[ -n "$c" ] || { held=0; return 0; }; '
        'held=${c#"$h_"}; held=${held%"$l_"}; '
        '[[ $held =~ ^[1-9][0-9]{0,8}$ ]] && [ "$c" = "$h_$held$l_" ]; }; '
        'hold() { held "$1" && [ $held = $2 ] || return 1; '
        'if [ $3 = 0 ]; then : > "$1"; else printf %s "$h_$3$l_" > "$1"; fi; }; '
    )


def _command(marker: str, body: str) -> str:
    return _frame_head(marker) + "{ " + body + "; } && finish; exit 1"


def _framed(marker: str, output: str) -> list[list[str]]:
    """The lines a command wrote with `e`, each split at its spaces: only if the output is
    exactly the beginning, those lines, each behind the marker, and the end with their count;
    anything else (a line more or less, another line anywhere, a missing end) is refused."""
    lines = output.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    lines = [line[:-1] if line.endswith("\r") else line for line in lines]
    if not lines or lines[0] != f"{marker} begin":
        raise _garbled("no beginning")
    end = lines[-1].split(" ")
    if len(lines) < 2 or len(end) != 3 or end[:2] != [marker, "end"] \
            or end[2] != str(len(lines) - 2):
        raise _garbled("no end, or an end that does not count the lines")
    out = []
    for line in lines[1:-1]:
        parts = line.split(" ")
        if len(parts) < 2 or parts[0] != marker:
            raise _garbled("a line of another form")
        out.append(parts[1:])
    return out


class PostMachine:
    """The few commands the harness runs on the model's machine for the post program, each in a
    bash that reads no startup file, as the model's account (with the harness's own account,
    Settings.vm_harness_user, through sudo from it, so none of the model's startup files takes
    part; without it, after the model's login shell has read its ~/.bashrc: world.shell
    remote_command). `root` is put in front of every path (a
    folder in tests; empty on the model's machine), as world.files.ShellFiles does. `stop`: while it
    says True no command begins, and one under way is ended at once (PostCalledOff): a stop
    of any kind, the PC switch, an emergency stop (Harness._worker_allowed).

    Everything that comes back is taken as untrusted (anything on the model's machine may be
    replaced, the shell too): each command writes only lines of a fixed form behind a marker
    made for it on this PC, every name and contents of the model's travel base64-encoded, error
    output is thrown away on the model's machine, and a reply not exactly of the form asked for is
    refused whole (PostUnavailable: tried again later). A request is taken back only by an id
    of REQUEST_ID's form and at most REQUEST_BYTES of its contents, read as a name or not at
    all (`Posting._post_asked_for`)."""

    def __init__(self, shell: Shell, root: str = "", home: str = "/home/user",
                 max_chars: int = 20_000, zone: str = "UTC0",
                 stop: Optional[Callable[[], bool]] = None, gate: int = 105_000,
                 noter: Optional[Callable[[list[dict]], None]] = None, crossing: bool = False,
                 says_read: bool = False):
        self.shell = shell
        self.quiet = False
        self.safe_send = True
        self.send_files = False
        self._setup_token = secrets.token_hex(12)
        self.says_read = says_read
        self.gate = gate
        self.crossing = crossing
        self.root = root.rstrip("/")
        self.home = home.rstrip("/")
        self.max_chars = max_chars
        self.max_bytes = max_chars * 4
        self.zone = zone
        self.stop = stop or (lambda: False)
        self.wrote: list[dict] = []


        self._wrote_lock = threading.Lock()
        self.noter = noter

    def _note(self, entries: list[dict], his: bool = False) -> None:
        """Note, for the owner's record of the model's files, what a command is about to write or move
        on the model's machine: BEFORE the command runs, so no kill between the write and its note can
        leave a file of the harness's listed as the model's. Each note names the exact path, the type
        ("f" a file, always with the sha256 of the exact contents written, each state of a file
        written in pieces included; "d" a folder) and what it is ("k"): the record marks an
        event only with all of these the same (ownerview._mark_with), so no file of the model's with
        other contents, or of another type, is ever marked. `the model's`: a write the model's own acts make
        the harness do (bounded: ownerview.NOTES_HIS_PER_HOUR). A write found not made is
        withdrawn (`_withdraw`). At once through `noter` (the life's harness-writes.jsonl);
        without one, or when it fails, kept in `wrote` and noted after the sync
        (`Posting._post_note_writes`)."""
        if his:
            entries = [dict(e, _his=True) for e in entries]
        if self.noter is not None:
            try:
                self.noter(entries)
                return
            except Exception:
                pass
        self.add_wrote(entries)

    def add_wrote(self, entries: list[dict]) -> None:
        with self._wrote_lock:
            self.wrote.extend(entries)

    def take_wrote(self) -> list[dict]:
        """What `wrote` holds, taken out of it."""
        with self._wrote_lock:
            wrote, self.wrote = self.wrote, []
        return wrote

    def _withdraw(self, paths: list[str]) -> None:
        """The notes of `paths` withdrawn: the write they announced was not made."""
        self._note([{"path": p, "cancel": True} for p in paths])

    @staticmethod
    def _file(path: str, data: bytes, k: str, **more) -> dict:
        return {"path": path, "type": "f", "sha256": hashlib.sha256(data).hexdigest(), "k": k,
                **more}

    @staticmethod
    def _states(path: str, pieces: list[bytes], of: str) -> list[dict]:
        """A file written in `pieces` beside `of`: one note for each state it is in after a
        piece, by its exact contents (seen by a round, removed when moved into place)."""
        out, h = [], hashlib.sha256()
        for piece in pieces:
            h.update(piece)
            out.append({"path": path, "type": "f", "sha256": h.copy().hexdigest(), "k": "part",
                        "of": of, "events": ["appeared", "changed", "deleted"]})
        return out

    def _p(self, path: str) -> str:
        return shlex.quote(self.root + path)

    @property
    def post_dir(self) -> str:
        return f"{self.home}/Post"

    def _guard(self, *folders: str) -> str:
        """A part of a command that ends it, saying so, while ~/Post or one of `folders` in it
        is a link."""
        paths = [("Post", self.post_dir)] + [(f"Post/{f}", f"{self.post_dir}/{f}")
                                             for f in folders]
        tests = " || ".join(f"[ -L {self._p(p)} ]" for _, p in paths)
        return (f"if {tests}; then e linked; "
                + "; ".join(f"[ -L {self._p(p)} ] && e link {w}" for w, p in paths)
                + "; finish; fi")

    def _run(self, command: str, timeout: float = TIMEOUT) -> str:
        if _called_off(self.stop):
            raise PostCalledOff("a stop, the PC switch or an emergency stop")
        try:
            if _takes_cancel(self.shell):
                result = self.shell.run(command, timeout, login=False,
                                        cancel=_CalledOff(self.stop))
            else:
                result = self.shell.run(command, timeout, login=False)
        except Cancelled as e:
            raise PostCalledOff("ended part way by a stop, the PC switch or an emergency "
                                "stop") from e
        except MachineUnreachable as e:

            raise PostUnreachable(f"the model's machine was not reached: {said_output(str(e))}") from e
        if result.timed_out or result.exit_code != 0:

            raise PostUnavailable(f"exit code {result.exit_code}: {said_output(result.output)}")
        return result.output

    def is_folder(self, path: str) -> bool:
        """Whether a folder is there, and no link."""
        at = self._p(path)
        return "yes" in self._run(f"[ -L {at} ] || [ ! -d {at} ] || echo yes")

    def _ask(self, body: str, timeout: float = TIMEOUT, dots: bool = False) -> list[list[str]]:
        """Run `body` framed (`_frame_head`, `_framed`); the lines it wrote with `e`.
        PostLinked when it ended at a `_guard`. `dots`: the command writes a line of dots
        (and nothing else) right after its beginning (`wait_requests`)."""
        marker = secrets.token_hex(12)
        output = self._run(_command(marker, body), timeout)
        if dots:
            head, sep, rest = output.partition("\n")
            line, sep2, rest = rest.partition("\n")
            if not sep or not sep2 or not re.fullmatch(r"\.*\r?", line):
                raise _garbled("no line of dots")
            output = head + "\n" + rest
        lines = _framed(marker, output)
        if lines and lines[0] == ["linked"]:
            which = []
            for parts in lines[1:]:
                if len(parts) != 2 or parts[0] != "link" or parts[1] not in _LINKS:
                    raise _garbled("a link line of another form")
                which.append("~/" + parts[1])
            raise PostLinked(which)
        return lines

    def _fits(self, body: str) -> bool:
        """Measure the entire framed line including the transport's quoting."""
        command = _command("0" * 24, body)
        measure = getattr(self.shell, "line_length", None)
        units = measure(command, TIMEOUT, login=False) if measure else line_units([command])
        return units <= COMMAND_LINE_MAX

    def _install(self, path: str, data: bytes, mode: str, over: bytes | None = None) -> str:
        """A single command holds each setup file. Publish only at an absent path, or, with
        `over`, only in place of an ordinary file with exactly those contents."""
        folder, name = path.rsplit("/", 1)
        tmp = f"{folder}/.{name}.part.{self._setup_token}"
        guard = self._guard() + "; " if path.startswith(self.post_dir) else ""
        target = self._p(path)
        encoded = base64.b64encode(data).decode("ascii")
        publish = f'ln -T -- "$tmp" {target}'
        there = f"[ -e {target} ] || [ -L {target} ]"
        if over is not None:
            digest = hashlib.sha256(over).hexdigest()
            same = (
                f"[ -f {target} ] && [ ! -L {target} ] && "
                f'[ "$(sha256sum < {target} | cut -c1-64)" = {digest} ]'
            )
            guard += f"{{ {same}; }} || {{ e there; finish; }}; "
            publish = f'{same} && mv -f -T -- "$tmp" {target}'
            there = ":"
        body = (
            f"{guard}mkdir -p -- {self._p(folder)} && tmp={self._p(tmp)} && "
            'set -C && set -o pipefail && if [ -e "$tmp" ] || [ -L "$tmp" ]; then '
            "e unavailable; elif { "
            """trap 'rm -f -- "$tmp"' EXIT; """
            f'printf %s {encoded} | base64 -d; }} > "$tmp"; then '
            f'if chmod {mode} "$tmp" && {publish}; then e made; '
            f"elif {there}; then e there; else false; fi; "
            "else e unavailable; fi"
        )
        if not self._fits(body):
            raise PostUnavailable("a setup file exceeds the command line limit")
        self._note([self._file(path, data, "made")])
        self._note(self._states(tmp, [data], path))
        done = self._ask(body)
        if done == [["unavailable"]]:
            self._withdraw([path, tmp])
            self._setup_token = secrets.token_hex(12)
            raise PostUnavailable("a temporary setup file could not be created")
        if done == [["there"]]:
            self._withdraw([path])
            return "there"
        if done != [["made"]]:
            raise _garbled("a line of another form in the set-up")
        return "made"

    def set_up(
        self, made_cb: Callable[[list[str], int, dict | None], None] | None = None
    ) -> list[tuple[str, str]]:
        """Leave existing files untouched. Report the setup clock with the folders made,
        then each confirmed file, so a retry never has to infer who made an existing file."""
        found = []
        folders = [self.post_dir, f"{self.post_dir}/inbox", f"{self.post_dir}/outbox",
                   f"{self.post_dir}/sent", f"{self.home}/.local", f"{self.home}/.local/bin",
                   f"{self.home}/.local/share", f"{self.home}/.local/share/applications"]
        absent, moment, initial = self._observe_setup(folders)
        made_folders = self._setup_folders(absent)
        outbox = f"{self.post_dir}/outbox"
        if outbox in absent and outbox not in made_folders:

            remaining, moment, initial = self._observe_setup(folders)
            if outbox in remaining:
                raise PostUnavailable("the outbox disappeared during setup")
        found += [(path, "made folder") for path in made_folders]
        if made_cb is not None:
            made_cb(made_folders, moment, initial)
        for path, text, mode in (
            (f"{self.post_dir}/README", self._readme(), "644"),
            (
                f"{self.home}/.local/bin/post",
                program(self.max_chars, self.zone, self.says_read, safe_send=self.safe_send,
                        send_files=self.send_files),
                "755",
            ),
            (f"{self.home}/.local/share/applications/post.desktop", DESKTOP, "644"),
        ):
            how = self._setup_file(path, text.encode("utf-8"), mode)
            found.append((path, how))
            if how == "made" and made_cb is not None:
                made_cb([path], moment, initial)
        return found

    def _readme(self, listed: str = _LISTED) -> str:
        return readme(self.max_chars, self.gate, self.crossing, quiet=self.quiet, listed=listed,
                      send_files=self.send_files)

    def renew_readme(self) -> str:
        """The README of a life begun before says messages are listed by empty files: put the
        one of now in its place, if it is still the harness's. "made", else "there"."""
        before = self._readme(_LISTED_BEFORE).encode("utf-8")
        return self._install(
            f"{self.post_dir}/README", self._readme().encode("utf-8"), "644", over=before
        )

    def _observe_setup(self, folders: list[str]) -> tuple[list[str], int, dict | None]:
        outbox = self._p(f"{self.post_dir}/outbox")
        listing = (
            f"if [ -d {outbox} ] && [ ! -L {outbox} ] && "
            f"files=$(set -o pipefail; LC_ALL=C timeout 5 find {outbox} -mindepth 1 "
            f"-maxdepth 1 -type f ! -name '.*' -printf '{_OUT_FORMAT}' "
            f"| head -z -n {OUTBOX_LOOKED} | base64 -w 0); "
            'then e snapshot "x$files"; fi'
        )
        missing = self._ask(
            "; ".join(
                [self._guard(), "nf=0"]
                + [
                    f"if {{ [ -e {self._p(f)} ] || [ -L {self._p(f)} ]; }} && "
                    f"[ ! -d {self._p(f)} ]; then e notfolder {k}; nf=1; fi"
                    for k, f in enumerate(folders)
                ]
                + ["[ $nf -eq 0 ] || finish", 'e now "$(date +%s%N)"']
                + [
                    f"{{ [ -e {self._p(f)} ] || [ -L {self._p(f)} ] || e missing {k}; }}"
                    for k, f in enumerate(folders)
                ]
                + [listing]
            )
        )
        initial = _setup_files(missing)
        absent, moment = self._setup_listing(missing, folders)
        return absent, moment, initial

    def _setup_listing(self, missing: list[list[str]], folders: list[str]) -> tuple[list[str], int]:
        """Check every reported folder against the paths in the setup command."""
        pair_size = 2
        if not missing or any(len(row) != pair_size for row in missing):
            raise _garbled("a line of another form in the set-up")
        kind, value = missing[0]
        if kind not in {"now", "notfolder"}:
            raise _garbled("the set-up's clock")
        expected = "missing" if kind == "now" else "notfolder"
        paths = []
        for label, index in missing[1:] if kind == "now" else missing:
            if label != expected:
                raise _garbled("a line of another form in the set-up")
            k = _number(index)
            if k >= len(folders) or folders[k] in paths:
                raise _garbled("a folder not asked about in the set-up")
            paths.append(folders[k])
        if kind == "notfolder":
            raise PostNotFolder(["~" + path[len(self.home) :] for path in paths])
        return paths, _number(value, signed=True)

    def _setup_folders(self, absent: list[str]) -> list[str]:
        """Only successful exclusive creations establish which folders setup made."""
        if not absent:
            return []
        self._note(
            [{"path": path, "type": "d", "k": "folder", "events": ["appeared"]} for path in absent]
        )
        commands = [self._guard(), f"mkdir -p -- {self._p(self.home)} || exit 1"]
        for path in absent:
            p = self._p(path)
            commands.append(
                f"if mkdir -- {p}; then e made; elif [ -d {p} ]; then e there; else exit 1; fi"
            )
        lines = self._ask("; ".join(commands))
        if len(lines) != len(absent) or any(line not in (["made"], ["there"]) for line in lines):
            raise _garbled("a line of another form in the set-up")
        made = []
        for path, result in zip(absent, lines, strict=True):
            if result == ["made"]:
                made.append(path)
            else:
                self._withdraw([path])
        return made

    def _setup_file(self, path: str, data: bytes, mode: str) -> str:
        p = self._p(path)
        there = self._ask(f"if [ -e {p} ] || [ -L {p} ]; then e there; else e not-there; fi")
        if there == [["not-there"]]:
            return self._install(path, data, mode)
        if there == [["there"]]:
            return "there"
        raise _garbled("a line of another form in the set-up")

    def place(self, name: str) -> str:
        """List a message in ~/Post/inbox: an empty file named `entry_of(name)`, made only where
        nothing is at that path (a file already there, the model's or one this made before a stop, is
        left as it is: it lists the message all the same). Returns "made" or "there". Its line
        (UNREAD_LINE) follows at once (`lines_off`, `write_lines`): its number depends on all.
        PostLinked while ~/Post or its inbox is a link."""
        if not _NAME.fullmatch(name):
            raise ValueError(f"not a name of a message: {name!r}")
        entry = entry_of(name)
        inbox = f"{self.post_dir}/inbox"
        self._note([self._file(f"{inbox}/{entry}", b"", "listing")])

        out = self._ask(f"{self._guard('inbox')}; mkdir -p -- {self._p(inbox)} && "
                        f"cd -P {self._p(inbox)} && t={shlex.quote(entry)} && "
                        f"if [ -e \"$t\" ] || [ -L \"$t\" ]; then e there; else "
                        f"set -C && : > \"$t\" && e made; fi")
        if out not in ([["made"]], [["there"]]):
            raise _garbled("the listing of a message")
        if out == [["there"]]:
            self._withdraw([f"{inbox}/{entry}"])
        return out[0][0]

    def missing(self, names: list[str]) -> list[str] | None:
        """Of the messages `names`, those not listed in ~/Post/inbox (nothing at their entry's path,
        not even a link), without writing; None when ~/Post/inbox is not a folder
        that can be entered (not there, or something else). PostLinked while ~/Post or its inbox
        is a link."""
        if not names:
            return []
        for name in names:
            if not _NAME.fullmatch(name):
                raise ValueError(f"not a name of a message: {name!r}")
        return self._missing(names)

    def _missing(self, names: list[str]) -> list[str] | None:
        inbox = self._p(f"{self.post_dir}/inbox")
        entries = " ".join(shlex.quote(entry_of(name)) for name in names)
        body = (
            f"{self._guard('inbox')}; if [ -d {inbox} ] && cd -P {inbox}; then "
            f'for t in {entries}; do if [ -e "$t" ] || [ -L "$t" ]; '
            "then e there; else e missing; fi; done; else e nofolder; fi"
        )
        if not self._fits(body):
            if len(names) == 1:
                raise PostUnavailable("an inbox check exceeds the command line limit")
            half = len(names) // 2
            left = self._missing(names[:half])
            if left is None:
                return None
            right = self._missing(names[half:])
            return None if right is None else left + right
        out = self._ask(body)
        if out == [["nofolder"]]:
            return None
        if len(out) != len(names) or any(line not in (["there"], ["missing"]) for line in out):
            raise _garbled("the look at the listed messages")
        return [name for name, line in zip(names, out, strict=True) if line == ["missing"]]

    def lines_off(self, unread: list[str], read: list[str]) -> list[tuple[str, int, int]]:
        """Of the messages listed in ~/Post/inbox, those whose file does not hold what it should
        (the line with its number for `unread` ones, nothing for `read` ones) while it is still
        the harness's own: each with the number it should hold and the one it holds (0:
        nothing). The numbers are those `post` gives. Any other file is left out."""
        names = [*unread, *read]
        for name in names:
            if not _NAME.fullmatch(name):
                raise ValueError(f"not a name of a message: {name!r}")
        off = []
        while names:
            part = names
            while not self._fits(body := self._lines_look(part, len(unread))):
                if len(part) == 1:
                    raise PostUnavailable("an inbox check exceeds the command line limit")
                part = part[: len(part) // 2]
            for kind, *fields in self._ask(body):
                numbers = tuple(map(_number, fields))
                if (
                    kind != "at"
                    or len(numbers) != len(("k", "number", "held"))
                    or numbers[0] >= len(part)
                ):
                    raise _garbled("the look at the lines of messages")
                off.append((part[numbers[0]], *numbers[1:]))
            names, unread = names[len(part) :], unread[len(part) :]
        return off

    def _lines_look(self, names: list[str], unread: int) -> str:
        """The names in the order `post` numbers them: the C order of the names of that shape."""
        inbox = self._p(f"{self.post_dir}/inbox")
        wanted = " ".join(f"[{entry_of(name)}]={k}" for k, name in enumerate(names))
        return (
            f"{self._guard('inbox')}; {{ [ -d {inbox} ] && cd -P {inbox}; }} || finish; "
            f"{_held_functions()}LC_ALL=C; n=0; declare -A want=({wanted}); "
            f"shape='^{ENTRY_SHAPE}$'; for t in *; do "
            "[[ $t =~ $shape ]] || continue; n=$((n + 1)); k=${want[$t]}; "
            '[ -n "$k" ] && held "$t" || continue; '
            f"s=$n; [ $k -lt {unread} ] || s=0; "
            "[ $s = $held ] || e at $k $s $held; done"
        )

    def write_lines(self, off: list[tuple[str, int, int]]) -> list[str]:
        """Put into each file of `lines_off` what it should hold, only if it still holds what it
        held then. The messages whose file was written."""
        inbox = f"{self.post_dir}/inbox"
        written = []
        while off:
            part = off
            while not self._fits(body := self._lines_write(part)):
                if len(part) == 1:
                    raise PostUnavailable("a message's line exceeds the command line limit")
                part = part[: len(part) // 2]
            states = [(f"{inbox}/{entry_of(name)}", number) for name, number, _ in part]

            self._note(
                [self._file(path, b"", "listing") for path, _ in states]
                + [
                    self._file(path, UNREAD_LINE.format(n=number).encode("ascii"), "listing")
                    for path, number in states
                    if number
                ]
            )
            out = self._ask(body)
            if len(out) != len(part) or any(line not in (["wrote"], ["left"]) for line in out):
                raise _garbled("the lines of messages")
            left = [path for (path, _), line in zip(states, out, strict=True) if line == ["left"]]
            if left:
                self._withdraw(left)
            written += [
                name for (name, _, _), line in zip(part, out, strict=True) if line == ["wrote"]
            ]
            off = off[len(part) :]
        return written

    def _lines_write(self, off: list[tuple[str, int, int]]) -> str:
        inbox = self._p(f"{self.post_dir}/inbox")
        writes = "; ".join(f"w {entry_of(name)} {held} {number}" for name, number, held in off)
        return (
            f"{self._guard('inbox')}; {_held_functions()}"
            'w() { if hold "$@"; then e wrote; else e left; fi; }; '
            f"cd -P {inbox} && {{ {writes}; }}"
        )



    _request_skip = 0

    def wait_requests(self, seconds: int = SERVE_SECONDS) -> list[tuple[str, bytes | None]] | None:
        """Look in ~/Post/requests every SERVE_SLICE seconds. An exhausted batch offset
        gets one immediate check from the start. Otherwise wait in one command
        for at most `seconds`, and ends as soon as a request is there: the requests then there
        (at most MAX_REQUESTS; ordinary files named <16 hex digits>.request, not links), each as
        its id and its first REQUEST_BYTES bytes, or None for a failed read or encoding.
        Nothing is taken up or changed. It writes a dot
        at each look, so a connection gone (a stop, the harness ended) ends it at its next look.
        [] when none came (or there is no ~/Post/requests yet). None, at once, when ~/Post
        cannot be entered (it is not there, or cd fails there). PostLinked while ~/Post or its
        requests folder is a link."""
        pattern = "[0-9a-f]" * 16 + ".request"
        folder = self._p(self.post_dir)


        select = (
            f"awk -v skip={self._request_skip} -v cap={MAX_REQUESTS} "
            "'NR > skip {print; if (++n == cap) exit 42}'"
        )
        find = (
            f"LC_ALL=C timeout {READ_SECONDS} find requests -maxdepth 1 -type f "
            f"-name {shlex.quote(pattern)}"
        )
        body = "; ".join(
            [

                f"end_=$((SECONDS + {int(seconds)}))",
                f"while :; do if [ -L {folder} ]; then "
                "printf '\\n'; e linked; e link Post; finish; fi; "
                f"if [ ! . -ef {folder} ]; then cd -P {folder} 2>/dev/null || "
                "{ printf '\\n'; e none; finish; }; fi; "
                "if [ -L requests ]; then printf '\\n'; e linked; "
                "e link Post/requests; finish; fi; "
                f"if [ -d requests ]; then probe=$({find} -print -quit) || exit 1; "
                '[ -n "$probe" ] && break; fi; '
                f"[ $SECONDS -ge $end_ ] && break; printf .; sleep {SERVE_SLICE}; done",
                "printf '\\n'",
                f"if [ -d requests ]; then names=$({find} -printf '%f\\n' | {select}; "
                """case "${PIPESTATUS[*]}" in '0 0'|'0 42'|'141 42') :;; """
                "*) exit 1;; esac) || exit 1; "
                'if [ -n "$names" ]; then while IFS= read -r n_; do '
                f"if raw=$(set -o pipefail; timeout {READ_SECONDS} head -c {REQUEST_BYTES} "
                '-- "requests/$n_" | base64 -w 0); then e request "${n_%.request}" "x$raw"; '
                'else e request "${n_%.request}" -; fi; '
                'done <<< "$names"; fi; fi',
                "e done",
            ]
        )
        lines = self._ask(body, timeout=seconds + TIMEOUT, dots=True)
        if lines == [["none"]]:
            return None
        if not lines or lines[-1] != ["done"] or len(lines) - 1 > MAX_REQUESTS:
            raise _garbled("the look in ~/Post/requests")
        out = []
        for parts in lines[:-1]:
            if len(parts) != 3 or parts[0] != "request" or not _REQUEST_ID.fullmatch(parts[1]) \
                    or parts[1] in [r for r, _ in out]:
                raise _garbled("the look in ~/Post/requests")
            data = None if parts[2] == "-" else _decoded(parts[2])
            if data is not None and len(data) > REQUEST_BYTES:
                raise _garbled("the look in ~/Post/requests")
            out.append((parts[1], data))
        skipped = self._request_skip
        self._request_skip = skipped + MAX_REQUESTS if len(out) == MAX_REQUESTS else 0
        if skipped and not out:
            return self.wait_requests(0)
        return out

    def _requests_guard(self) -> str:
        return (self._guard("requests") + f"; cd -P {self._p(self.post_dir + '/requests')} "
                f"|| exit 1")

    _folders_noted = False

    def _post_folders(self) -> list[dict]:
        """The two folders the program post makes at post read (`mkdir -p` in its `show`), noted
        once by this machine's commands (the first answer), as folders: they mark only a
        folder's event at that path, in the round that follows (ownerview.PATH_ONLY_SLACK)."""
        if self._folders_noted:
            return []
        self._folders_noted = True
        return [{"path": f"{self.post_dir}/{f}", "type": "d", "k": "post-folder",
                 "events": ["appeared"]} for f in ("requests", "read")]

    def answer(self, rid: str, text: str, pictures: list[tuple[int, str, int]],
               entry: Optional[str] = None, request: Optional[bytes] = None) -> str:
        """Answer request `rid` with the text of a message: take it up (renamed <rid>.taken;
        "gone" when it is no longer there: `post` gave up waiting), then write the text as
        <rid>.answer (written beside it first, so it appears whole), and, before it, a list of
        the pictures that follow (`pictures`: number, kind, bytes) as <rid>.pictures. Returns
        "handed" once <rid>.answer is in place, or "gone". PostLinked while ~/Post or its
        requests folder is a link. Noted first, for the owner's record (`_note`), each by its
        exact contents: those files (and each state of the part written beside the answer),
        and, with `entry` (the name the message is listed under), ~/Post/read/<entry>.txt, where
        post moves the answer; with `request` (the request's whole contents, as taken up), the
        request under the names post and the harness give it. The line of that entry's own file
        (UNREAD_LINE) is taken out just before the answer is there."""
        if not _REQUEST_ID.fullmatch(rid):
            raise ValueError(f"not a request: {rid!r}")
        data = text.encode("utf-8")
        encoded = base64.b64encode(data).decode("ascii")
        chunks = [encoded[n:n + ANSWER_CHUNK] for n in range(0, len(encoded), ANSWER_CHUNK)] or [""]
        listing = "".join(f"{k} {kind} {size}\n" for k, kind, size in pictures)
        tmp = f".{rid}.answer.part"
        here = f"{self.post_dir}/requests"
        notes = self._post_folders() + self._states(
            f"{here}/{tmp}", [base64.b64decode(c) for c in chunks], f"{here}/{rid}.answer") + [
            self._file(f"{here}/{rid}.answer", data, "answer")]
        if listing:
            notes += [self._file(f"{here}/.{rid}.pictures.part", listing.encode("ascii"), "part",
                                 of=f"{here}/{rid}.pictures",
                                 events=["appeared", "changed", "deleted"]),
                      self._file(f"{here}/{rid}.pictures", listing.encode("ascii"), "pictures")]
        if request is not None:
            notes += [self._file(f"{here}/{rid}.{name}", request, name)
                      for name in ("request", "taken", "lapsed")]
        if entry is not None and _ENTRY.fullmatch(entry):
            notes.append(self._file(f"{self.post_dir}/read/{entry}.txt", data, "copy"))
            notes.append(self._file(f"{self.post_dir}/inbox/{entry}", b"", "listing"))
        self._note(notes, his=True)
        for n, chunk in enumerate(chunks):
            steps = [self._requests_guard()]
            if n == 0:
                steps.append(f"mv -T -- {rid}.request {rid}.taken || {{ e gone; finish; }}")
                steps.append(f"rm -f -- {tmp} && (set -C && printf %s {shlex.quote(chunk)} "
                             f"| base64 -d > {tmp}) || exit 1")
            else:
                steps.append(f"[ -f {tmp} ] && [ ! -L {tmp} ] && printf %s {shlex.quote(chunk)} "
                             f"| base64 -d >> {tmp} || exit 1")
            if n == len(chunks) - 1:
                if listing:
                    steps.append(f"rm -f -- .{rid}.pictures.part && (set -C && printf %s "
                                 f"{shlex.quote(listing)} > .{rid}.pictures.part) && "
                                 f"mv -f -T -- .{rid}.pictures.part {rid}.pictures || exit 1")
                if entry is not None and _ENTRY.fullmatch(entry):
                    steps.append(self._clear_line(entry))
                steps.append(f"mv -f -T -- {tmp} {rid}.answer || exit 1")
                steps.append("e handed")
            out = self._ask("; ".join(steps))
            if out == [["gone"]] and n == 0:
                self._withdraw([x["path"] for x in notes if x.get("type") == "f"])
                return "gone"
            if out != ([["handed"]] if n == len(chunks) - 1 else []):
                raise _garbled("the answer to a request")
        return "handed"

    def _clear_line(self, entry: str) -> str:
        """Beside ~/Post/requests: the file of a message about to be handed over is empty again,
        if it holds its line. Never a reason for the answer to fail."""
        file = f"../inbox/{shlex.quote(entry)}"
        return (
            f"{_held_functions()}if [ ! -L ../inbox ] && held {file} && [ $held != 0 ]; then "
            f"hold {file} $held 0 || :; fi"
        )

    def refuse(self, rid: str) -> str:
        """Answer request `rid` with nothing: take it up and leave an empty <rid>.none ("post"
        says no such message came). "refused", or "gone" when it is no longer there. Noted
        first (`_note`): the files the harness writes (not the request, which asked for no
        message the harness listed, nor its folders: they may be anything the model made)."""
        if not _REQUEST_ID.fullmatch(rid):
            raise ValueError(f"not a request: {rid!r}")
        here = f"{self.post_dir}/requests"
        notes = [self._file(f"{here}/.{rid}.none.part", b"", "part", of=f"{here}/{rid}.none",
                            events=["appeared", "changed", "deleted"]),
                 self._file(f"{here}/{rid}.none", b"", "none")]
        self._note(notes, his=True)
        out = self._ask(f"{self._requests_guard()}; mv -T -- {rid}.request {rid}.taken || "
                        f"{{ e gone; finish; }}; rm -f -- .{rid}.none.part && "
                        f"(set -C && : > .{rid}.none.part) && mv -f -T -- .{rid}.none.part "
                        f"{rid}.none && e refused")
        if out not in ([["refused"]], [["gone"]]):
            raise _garbled("the answer to a request")
        if out == [["gone"]]:
            self._withdraw([x["path"] for x in notes])
        return out[0][0]

    def put_picture(self, entry: str, k: int, kind: str, data: bytes, start: int = 0,
                    steps: Optional[int] = None) -> tuple[Optional[int], int]:
        """Write a picture of a fetched message as ~/Post/read/<entry>.picture-<k>.<kind>, in
        pieces of PICTURE_CHUNK base64 characters, one command each, from piece `start`, at most
        `steps` pieces (all, when None): beside it first (.<name>.part), and moved into place
        once whole and its sha256 is that of `data`. Returns the piece to write next (None once
        the picture is in place) and how many commands ran. A part not found as the pieces
        before left it (not an ordinary file, or not of their size), or whole and not `data`, is
        begun again from the first piece (`start` 0 is returned). PostLinked while ~/Post or its
        read folder is a link."""
        if not _ENTRY.fullmatch(entry) or kind not in ("png", "jpg") or not 1 <= k <= 9:
            raise ValueError("not a picture of a message")
        name = f"{entry}.picture-{k}.{kind}"
        path = f"{self.post_dir}/read/{name}"
        tmp = f".{name}.part"
        encoded = base64.b64encode(data).decode("ascii")
        chunks = [encoded[n:n + PICTURE_CHUNK]
                  for n in range(0, len(encoded), PICTURE_CHUNK)] or [""]
        sha = hashlib.sha256(data).hexdigest()


        last = len(chunks) if steps is None else min(len(chunks), start + steps)
        states = self._states(f"{self.post_dir}/read/{tmp}",
                              [base64.b64decode(c) for c in chunks[:last]], path)[start:last]
        self._note(states + [self._file(path, data, "picture")], his=True)
        ran = 0
        n = start
        while n < len(chunks) and (steps is None or ran < steps):
            parts = [self._guard("read"),
                     f"mkdir -p -- {self._p(self.post_dir + '/read')} && "
                     f"cd -P {self._p(self.post_dir + '/read')} || exit 1",
                     f"t_={shlex.quote(tmp)}"]
            if n == 0:
                parts.append(f"rm -f -- \"$t_\" && (set -C && printf %s {shlex.quote(chunks[0])} "
                             f"| base64 -d > \"$t_\") || exit 1")
            else:

                parts.append(f"if [ -f \"$t_\" ] && [ ! -L \"$t_\" ] && "
                             f"[ \"$(stat -c %s -- \"$t_\")\" = {n * PICTURE_CHUNK // 4 * 3} ]; "
                             f"then printf %s {shlex.quote(chunks[n])} | base64 -d >> \"$t_\" "
                             f"|| exit 1; else e again; finish; fi")
            if n == len(chunks) - 1:
                parts.append(f"if [ \"$(sha256sum < \"$t_\" | cut -c1-64)\" = {sha} ] && "
                             f"mv -f -T -- \"$t_\" {shlex.quote(name)}; then e put; "
                             f"else e again; fi")
            else:
                parts.append("e piece")
            out = self._ask("; ".join(parts))
            ran += 1
            if out == [["again"]]:
                return 0, ran
            if out != ([["put"]] if n == len(chunks) - 1 else [["piece"]]):
                raise _garbled("a picture's put")
            n += 1
        if n < len(chunks):
            return n, ran
        return None, ran

    def look(self) -> Optional[Look]:
        """One look at ~/Post: the model's machine's clock, which of ~/Post and its folders are links
        (only that, when any is), and the names, sizes and times of change of the newest
        OUTBOX_LOOKED files of ~/Post/outbox (ordinary files, not links, no dot names). Nothing
        of the model's is read. None when there is no ~/Post."""
        P = self._p(self.post_dir)
        body = [
            f'if [ -L {P} ]; then e now "$(date +%s%N)"; e link Post; finish; fi',
            f"cd -P {P} || {{ e none; finish; }}",
            'e now "$(date +%s%N)"',
            'L=0; for d in inbox outbox sent requests read; do [ -L "$d" ] && '
            '{ e link "Post/$d"; L=1; }; done; [ $L -eq 0 ] || finish',
        ]
        body += [


            f"if [ -d outbox ]; then o=$(LC_ALL=C timeout 5 find outbox -mindepth 1 "
            f"-maxdepth 1 -type f ! -name '.*' -printf '{_OUT_FORMAT}' | LC_ALL=C sort -z -rn "
            f"| head -z -n {OUTBOX_LOOKED} | base64 -w 0; "
            """case "${PIPESTATUS[*]}" in '0 0 0 0'|'0 141 0 0') echo ' 0';; """
            """*) echo ' 1';; esac); """
            f"e outbox \"x${{o% *}}\" \"${{o##* }}\"; else e outbox - 0; fi",
            "e done"]
        lines = self._ask("; ".join(body))
        if lines == [["none"]]:
            return None
        if not lines or len(lines[0]) != 2 or lines[0][0] != "now":
            raise _garbled("the look")
        now_ns = _number(lines[0][1])
        look = Look(now_ns // NS, [], [], now_ns=now_ns)
        rest = lines[1:]
        while rest and rest[0][0] == "link":
            if len(rest[0]) != 2 or rest[0][1] not in _LINKS or "~/" + rest[0][1] in look.links:
                raise _garbled("the look's links")
            look.links.append("~/" + rest[0][1])
            rest = rest[1:]
        if look.links:
            if rest:
                raise _garbled("the look went on past a link")
            return look
        if len(rest) != 2 or [p[0] for p in rest] != ["outbox", "done"] \
                or len(rest[0]) != 3 or len(rest[1]) != 1:
            raise _garbled("the look")
        look.read_listing(rest[0][1], cut=rest[0][2] != "0")
        return look

    def fetch(self, raws: list[bytes]) -> list[Optional[Body]]:
        """Read files of ~/Post/outbox (by their names as the model's machine gives them), each whole
        up to max_bytes; for each its Body, or None when it is no longer an ordinary file
        there. PostLinked while ~/Post or its outbox is a link."""
        t = f"timeout {READ_SECONDS}"
        body = [
            self._guard("outbox"),
            f"cd -P {self._p(self.post_dir + '/outbox')} || exit 1",
            """version() { LC_ALL=C find "./$f" -maxdepth 0 -type f """
            """-printf '%s:%D:%i %T@ %C@'; }""",
        ]
        for k, raw in enumerate(raws):
            b = base64.b64encode(raw).decode("ascii")
            body.append(
                f'n=$(printf %s {b} | base64 -d; printf x); f="${{n%x}}"; '
                'if a=$(version) && [ -n "$a" ]; then b=-; '
                f'if [ "${{a%%:*}}" -le {self.max_bytes} ]; then '
                f'b=$({t} base64 -w 0 -- "$f") && b="x$b" || b=-; fi; '
                f'if z=$(version) && [ -n "$z" ]; then e body {k} "$a" "$b" "$z"; '
                f"else e body {k} gone; fi; else e body {k} gone; fi"
            )
        body.append("e done")
        lines = self._ask("; ".join(body))
        if len(lines) != len(raws) + 1 or lines[-1] != ["done"]:
            raise _garbled("the read of outbox files")
        out: list[Optional[Body]] = []
        for k, parts in enumerate(lines[:-1]):
            if parts[:2] != ["body", str(k)]:
                raise _garbled("the read of outbox files")
            if parts[2:] == ["gone"]:
                out.append(None)
                continue
            if len(parts) != _BODY_FIELDS:
                raise _garbled("the read of outbox files")
            size, modified, changed, identity = version = _file_times(*parts[2:5])
            data = None if parts[5] == "-" else _decoded(parts[5])
            if data is not None and len(data) != size:
                data = None
            same = _file_times(*parts[6:]) == version
            out.append(Body(size, modified // NS, data, same, modified, changed, identity))
        return out

    def move_many(self, files: list[tuple[bytes, str, Optional[int], Optional[int]]]) -> list[str]:
        """Move each of `files` (its name as the model's machine gives it, the sha256, size and time of
        change it was taken with) from ~/Post/outbox to ~/Post/sent, in batches, if it
        still holds what was taken (a free name there: <k>-<name> when <name> is taken). For
        each: "moved"; "gone" when it is not there, or is there with another size or time of
        change or other text; "busy" when it is there as it was and its read did not finish
        (READ_SECONDS); "stuck" when it is there as it was and could not be moved. PostLinked
        while ~/Post, its outbox or its sent is a link.

        Each move is noted for the owner's record before it is made (`_note`), under the one
        name in ~/Post/sent it may take: <name> first; when that is taken, the command moves
        nothing and says the first free <k>-<name>, which is then noted and moved to (a name
        taken again by then: "busy", tried again at the next sync). The notes of a move not
        made are withdrawn (`_withdraw`), so none is left to mark a later act of the model's."""
        out: list[Optional[str]] = [None] * len(files)
        ks = [1] * len(files)
        for _ in range(MOVE_TRIES):
            todo = [n for n, o in enumerate(out) if o is None]
            if not todo:
                break
            lines = self._move_command([files[n] for n in todo], [ks[n] for n in todo])
            for n, parts in zip(todo, lines, strict=True):
                if parts in (["stuck"], ["gone"], ["busy"]):
                    out[n] = parts[0]
                    self._withdraw([x["path"] for x in self._move_notes(files[n][0],
                                                                        files[n][1], ks[n])])
                    continue
                if len(parts) != 2 or parts[0] not in ("moved", "taken"):
                    raise _garbled("the move to ~/Post/sent")
                k = _number(parts[1])
                if parts[0] == "moved":
                    if k != ks[n]:
                        raise _garbled("the move to ~/Post/sent")
                    out[n] = "moved"
                else:
                    if not ks[n] < k <= MAX_SUFFIX:
                        raise _garbled("the move to ~/Post/sent")
                    self._withdraw([self._move_notes(files[n][0], files[n][1], ks[n])[1]["path"]])
                    ks[n] = k
        for n, o in enumerate(out):
            if o is None:
                self._withdraw([x["path"] for x in self._move_notes(files[n][0], files[n][1],
                                                                    ks[n])])
        return [o or "busy" for o in out]

    def _move_notes(self, raw: bytes, sha: str, k: int) -> list[dict]:
        """What a move to ~/Post/sent under the name numbered `k` (1: the name itself) is
        noted as: the paths as the model's machine has them, to match its events; the words that say
        what was done name them escaped (said_raw: no line break or mark of the model's in them)."""
        name = raw.decode("utf-8", "backslashreplace")
        moved = f"sent/{name}" if k == 1 else f"sent/{k}-{name}"
        said = said_raw(raw)
        said_moved = f"sent/{said}" if k == 1 else f"sent/{k}-{said}"
        return [
            {"path": f"{self.post_dir}/outbox/{name}", "type": "f", "sha256": sha,
             "events": ["deleted"], "k": "moved-out", "to": f"{self.post_dir}/{said_moved}"},
            {"path": f"{self.post_dir}/{moved}", "type": "f", "sha256": sha, "k": "moved-in",
             "from": f"{self.post_dir}/outbox/{said}"}]

    def _move_command(self, files: list[tuple[bytes, str, int | None, int | None]], ks: list[int]):
        """Commands that move each of `files` to ~/Post/sent under the name numbered as in
        `ks`, if that name is free; one line each: "moved K", "taken K" (the first free K after
        it; nothing moved), "gone", "busy" or "stuck"."""
        t = f"timeout {READ_SECONDS}"
        body = [
            self._guard("outbox", "sent"),
            f"cd -P {self._p(self.post_dir)} || exit 1",
            """version() { LC_ALL=C stat -c '%d:%i:%s:%y:%z' -- "$f"; }""",
        ]
        for (raw, sha, size, mtime), k0 in zip(files, ks, strict=True):
            if not _HEX64.fullmatch(sha):
                sha = "-"
            b = base64.b64encode(raw).decode("ascii")
            same = ("" if size is None or mtime is None else
                    f"[ \"$(stat -c %s -- \"$f\")\" != {int(size)} ] || "
                    f"[ \"$(stat -c %Y -- \"$f\")\" != {int(mtime)} ] || ")
            first = "sent/\"$n\"" if k0 == 1 else f"\"sent/{int(k0)}-$n\""
            body.append(
                f"n=$(printf %s {b} | base64 -d; printf x); n=\"${{n%x}}\"; f=outbox/\"$n\"; "
                f"if [ -f \"$f\" ] && [ ! -L \"$f\" ]; then "
                f"if {same}false; then e gone; elif ! v=$(version); then e busy; else "
                f"h=$({t} cat -- \"$f\" | sha256sum | cut -c1-64; exit \"${{PIPESTATUS[0]}}\"); "
                f"if [ $? -ne 0 ]; then e busy; elif [ \"$h\" != {sha} ]; then e gone; else "
                f"k={int(k0)}; t={first}; if mkdir -p sent; then "
                f"if [ -e \"$t\" ] || [ -L \"$t\" ]; then while [ -e \"$t\" ] || [ -L \"$t\" ]; "
                f"do k=$((k + 1)); [ $k -le {MAX_SUFFIX} ] || break; t=\"sent/$k-$n\"; done; "
                f"if [ $k -le {MAX_SUFFIX} ]; then e taken $k; else e stuck; fi; "
                'elif [ "$v" != "$(version)" ]; then e busy; '
                'elif mv -n -T -- outbox/"$n" "$t" && [ ! -e outbox/"$n" ]; then e moved $k; '
                f"else e stuck; fi; else e stuck; fi; fi; fi; "
                f"else e gone; fi")
        command = "; ".join(body)
        if not self._fits(command):
            if len(files) == 1:
                raise PostUnavailable("a move to ~/Post/sent exceeds the command line limit")
            half = len(files) // 2
            yield from self._move_command(files[:half], ks[:half])
            yield from self._move_command(files[half:], ks[half:])
            return
        for (raw, sha, _, _), k in zip(files, ks, strict=True):
            self._note(self._move_notes(raw, sha, k), his=True)
        lines = self._ask(command)
        if len(lines) != len(files):
            raise _garbled("the move to ~/Post/sent")
        yield from lines


def _called_off(stop: Callable[[], bool]) -> bool:
    try:
        return bool(stop())
    except Exception:
        return True


def _takes_cancel(shell: Shell) -> bool:
    try:
        params = inspect.signature(shell.run).parameters
    except (TypeError, ValueError):
        return False
    return "cancel" in params or any(p.kind == p.VAR_KEYWORD for p in params.values())





def check_text(data: Optional[bytes], max_chars: int) -> tuple[Optional[str], str]:
    """(text, "") when a file of the outbox is taken as the model's words; (None, why) when not."""
    if data is None:
        return None, f"it is more than {max_chars:,} characters"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None, "it is not text"
    if any((ord(c) < 32 and c not in TEXT_CONTROLS) or 0x7f <= ord(c) <= 0x9f for c in text):
        return None, "it is not text"
    if len(text) > max_chars:
        return None, f"it is more than {max_chars:,} characters"
    return text, ""



NOT_SENT = "{path} was not sent: {why}"
SET_UP_RECORD = "made on your machine where nothing was there: {paths}"
PUT_RECORD = "the message in item {item} was listed in ~/Post/inbox as {name}"


READ_RECORD = "the message in item {item} was fetched with post read"
NOT_POSTED = ("the message in item {item} could not be sent on from ~/Post/outbox; it was not "
              "sent, and {path} stays there")

SET_UP_LOG = "the post program was set up on the model's machine: {paths}"


DELIVERED = "post_delivered"
READ = "post_read"

LINKED = "post_linked"
NOT_ENTERED = "post_not_entered"

REQUESTS_ODD = "post_requests_odd"



LINED = "post_lined"
README_LINED = "post_readme_lined"


def delivered(store) -> list[dict]:
    return store.get(DELIVERED, []) or []


def unread_names(store) -> list[str]:
    """The messages listed in ~/Post/inbox, by the host record, not yet fetched with post read
    (the host record alone: nothing on the model's machine counts)."""
    done = set(store.get(READ, []) or [])
    return [d["name"] for d in delivered(store) if d["name"] not in done]


def held_now(s, store, answers: bool = False) -> bool:
    """Whether the model's context is in its last stage (Settings.handover "staged"): from the gate
    (handover_gate_tokens: the gate line shown, or a reply that took the context there) until
    the next context begins; the model's shell calls are not carried out then. A message sent then is
    held outside (not listed, nothing shown, no wake) and a request of post read is not answered.
    Between two contexts (no context open) nothing is held: the next step opens the next one.
    Read from the store alone (the owner's side uses it too). `answers`: whether a request of
    post read is left unanswered; with Settings.gate_after_crossing not yet for the reply that took
    the context there, whose shell calls are carried out (a message sent then is held all the
    same: no later reply of this context could fetch it)."""
    if getattr(s, "quiet_rollover", False):

        return False
    ctx = store.get("context_no")
    if ctx is None or getattr(s, "handover", "") != "staged":
        return False
    from .turnover import GATE, HANDOVER
    st = store.get(HANDOVER)
    if st and st.get("ctx") == ctx and int(st.get("shown") or 0) >= GATE:
        return True
    size = None if answers and getattr(s, "gate_after_crossing", False) \
        else store.get("context_size")
    if size and size.get("ctx") == ctx and int(size.get("tokens") or 0) >= s.handover_gate_tokens:
        return True
    return store.get("turnover_asked") == ctx



NOT_FOLDER_WORDS = ("{which} on the model's machine is not a folder: the door cannot be set up there; "
                    "messages wait outside")
LINKED_WORDS = ("{which} on the model's machine is a link, so nothing is put in or taken from ~/Post; "
                "mail to the model waits until it is not")
NOT_ENTERED_WORDS = (
    "At the last check, ~/Post on the model's machine could not be entered. "
    "Requests of post read could not be checked."
)
FAILING_WORDS = (
    "The program for messages could not be put on the model's machine, or does not work there now. "
    "Messages wait outside, and it is tried again. The Harness log says why."
)


def door_problem(s, store) -> Optional[str]:
    """What keeps the door from working on the model's machine, in plain words for the owner (the set-up
    cannot be done; a folder is a link; ~/Post cannot be entered), or None. (Read from the store
    alone: only the door as a program keeps these.)"""
    which = store.get(NOT_FOLDER)
    if which:
        return NOT_FOLDER_WORDS.format(which=", ".join(which))
    linked = store.get(LINKED)
    if linked:
        return LINKED_WORDS.format(which=", ".join(linked))
    if store.get(NOT_ENTERED):
        return NOT_ENTERED_WORDS
    return FAILING_WORDS if store.get(FAILING) else None


def pending_arrivals(store) -> int:
    """How many distinct deliveries are still unannounced and unfetched."""
    arrived = (store.get(OWED) or {}).get("arrived")
    return len(set(arrived).intersection(unread_names(store))) if arrived else 0


def arrivals_owed(store) -> bool:
    """Whether a newly listed message still ends a wait."""
    return bool(pending_arrivals(store))


def waiting_for_first(s, store) -> bool:
    """Settings.post_setup "first_message" and the door not yet set up on the model's machine."""
    return bool(s.post_program and s.post_setup == "first_message" and not store.get(SET_UP))


def as_shown(s, store):
    """The settings the model's tool list and description are made from: with Settings.post_setup
    "first_message", until the door is set up, those of a life with no door (door "none"),
    so that nothing the model is shown speaks of messages before any can pass; else `s` itself."""
    if waiting_for_first(s, store):
        import dataclasses
        return dataclasses.replace(s, door="none")
    return s


def _key(raw: bytes) -> str:
    """A file of ~/Post/outbox as the store knows it: its name, or, for a name that is not
    UTF-8, "/" and the bytes of its name in hex (no name holds a "/")."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return "/" + raw.hex()


def _refused(store) -> list[dict]:
    out = []
    for r in store.get(REFUSED, []) or []:
        if isinstance(r, str):
            name, _, sha = r.rpartition(" ")
            out.append({"key": name, "sha": sha, "size": None, "mtime": None})
        else:
            out.append(r)
    return out


def _bounded(refused: list[dict], listed) -> list[dict]:
    """At most REFUSED_MAX of what is kept of refused files: those of files `listed` (the look's
    keys; at most OUTBOX_LOOKED) all kept, then the newest; the oldest by their time of change
    (none known: first) let go, in the order kept."""
    if len(refused) <= REFUSED_MAX:
        return refused
    rank = sorted(range(len(refused)), reverse=True,
                  key=lambda i: (refused[i]["key"] in listed,
                                 refused[i].get("mtime") is not None,
                                 refused[i].get("mtime") or 0))
    keep = set(rank[:REFUSED_MAX])
    return [r for i, r in enumerate(refused) if i in keep]


class Posting:
    """Part of `loop.Harness`: the post program's sync (Settings.door "app")."""

    post: Optional[PostMachine] = None
    _post_last: Optional[float] = None
    _post_count = 0
    _post_young = False
    _post_young_looks = 0

    def _post_sync(self) -> int:
        """One sync of ~/Post with the outside mailbox. Returns how many messages were listed
        in ~/Post/inbox. Never raises (an interrupt aside): a sync that does not go through is
        said once in the host log and tried again at the next. Not while a stop of any kind is
        asked for or under way, the PC switch is on or an emergency stop is in force
        (`_worker_allowed`, as the other workers): a command of it under way then is ended at
        once (PostMachine `stop`); nothing is taken in twice or lost (see below)."""
        if self.post is None or not self._worker_allowed():
            return 0
        self._post_count = 0
        if self.post.noter is None:
            self.post.noter = self._post_note_now
        try:
            self._post_sync_once()
        except PostCalledOff:
            return 0
        except PostNotFolder as e:
            if self.store.get(NOT_FOLDER) != e.which:
                self.store.set(NOT_FOLDER, e.which)
                self._log(NOT_FOLDER_WORDS.format(which=", ".join(e.which)))
            return self._post_count
        except PostLinked as e:
            self._post_linked(e.which)
            return self._post_count
        except Exception as e:
            if not self.store.get(FAILING):
                self.store.set(FAILING, True)
                why = said_why(e)
                self._log(f"the post program's sync did not go through (tried again later): {why}")
            return self._post_count
        finally:
            self._post_last = self.clock()
            self._post_note_writes()
        if self.store.get(FAILING):
            self.store.set(FAILING, None)
            self._log("the post program's sync goes through again")
        return self._post_count

    def _post_linked(self, which: list[str]) -> None:
        if self.store.get(LINKED) != which:
            self.store.set(LINKED, which)
            self._post_flip("linked", True,
                            f"{', '.join(which) or '~/Post'} on the model's machine is a link: nothing "
                            f"is put in or taken from ~/Post until it is not; messages to the model "
                            f"wait outside")
        else:
            self._post_flip("linked", None)

    def _post_unlinked(self) -> None:
        if self.store.get(LINKED):
            self.store.set(LINKED, None)
            self._post_flip("linked", False, "nothing of ~/Post on the model's machine is a link any "
                            "more; the post program's sync goes on")

    def _post_flip(self, kind: str, began: Optional[bool], line: str = "") -> None:
        """A host-log line of a pair about ~/Post (`kind`): `began` True, the state begins (said
        as `line`); False, it ends (said only when its beginning was); None, it still holds (a
        beginning not said is said once FLIP_QUIET has passed). A beginning is said at most once
        in FLIP_QUIET seconds; one not said is counted, with its end, in the next that is (the
        model's machine can make the pair as often as it likes, and the host log keeps a bounded
        number of bytes). What `owner status` says is kept apart and stays true each time."""
        flips = self.__dict__.setdefault("_post_flips", {})
        f = flips.setdefault(kind, {"said": None, "n": 0, "open": False, "line": ""})
        now = self.clock()
        if began is False:

            if f["open"] or (f["said"] is None and not f["n"]):
                self._log(line)
            f["open"], f["line"] = False, ""
            return
        if began is True:
            f["n"] += 1
            f["line"] = line
        elif not f["line"]:
            return
        if f["said"] is not None and now - f["said"] < FLIP_QUIET:
            return
        more = f["n"] - 1
        self._log(f["line"] + (f" (and {more} more {'time' if more == 1 else 'times'} since this "
                               f"was last said, each ended again: said at most once in "
                               f"{FLIP_QUIET / 60:.0f} minutes)" if more > 0 else ""))
        f.update(said=now, n=0, open=True, line="")

    def _post_note_writes(self) -> None:
        """What the harness wrote or moved on the model's machine, for the owner's record of the model's files
        (ownerview: marked as put there by the harness, never taken for the model's)."""
        wrote = self.post.take_wrote() if self.post is not None else []
        if not wrote:
            return
        try:
            from .ownerview import note_harness_writes
            note_harness_writes(self.s, wrote, self.clock())
        except Exception as e:
            self._log(f"the record of what the post program wrote could not be kept: {said_why(e)}")

    def _post_note_now(self, entries: list[dict]) -> None:
        """PostMachine's `noter`: what it is about to write on the model's machine, noted at once for
        the owner's record of the model's files (from the sync and from the requests' thread)."""
        from .ownerview import note_harness_writes
        note_harness_writes(self.s, entries, self.clock())



    def _post_owe(self, kind: str, name: str, extra=None) -> None:
        """Owe the model's next time line a note of `kind` (call in the transaction that records what
        it says, so that it is said once whatever stops in between). "arrived": a message put
        in ~/Post/inbox (all are named); any other kind: counted, the first NOTES_EACH kept."""
        owed = dict(self.store.get(OWED) or {})
        if kind == "arrived":
            owed["arrived"] = list(owed.get("arrived", [])) + [name]
        else:
            entry = dict(owed.get(kind) or {"n": 0, "first": []})
            entry["n"] += 1
            if len(entry["first"]) < NOTES_EACH:
                entry["first"] = list(entry["first"]) + [[name, extra]]
            owed[kind] = entry
        self.store.set(OWED, owed)

    def _post_notes(self, counted: bool) -> list[str]:
        """The notes owed of ~/Post (`_post_owe`), as the model's time line says them, now said: each
        kind as `note_lines` says it. A message that arrived has no line of its own (the count
        line says it: `count_line`); what is owed of it ends a wait (`arrivals_owed`) until the
        count line is shown: `counted`, whether it is in what these notes are shown with. Call in
        the transaction that shows them."""
        owed = self.store.get(OWED)
        if not owed:
            return []
        arrived = None if counted else owed.get("arrived")
        self.store.set(OWED, {"arrived": arrived} if arrived else None)
        out = []
        for kind in sorted((k for k in owed if k != "arrived"), key=_kind_order):
            out += note_lines(kind, owed[kind]["n"], owed[kind]["first"])
        return out

    def _post_count_with_results(self, ctx: int) -> str | None:
        """(Settings.mail_with_results) The count line, for the results of the model's calls, when a
        message was listed that no line has said yet; else None. Call in the transaction that
        shows it."""
        if self.post is None or not self.s.mail_with_results:
            return None
        line, _ = notice_text(self.s, self.store, ctx, with_results=True)
        return line

    def _post_list_waiting(self) -> None:
        """(Settings.mail_with_results) A message that came while the model's calls ran is listed
        before their results are shown, so that they say it; nothing is looked at when none waits
        outside or it is held (held_now), nor while the syncs do not go through (the step's own
        tries again)."""
        if self.post is not None and self.s.mail_with_results and self.s.post_notice \
                and not self.store.get(FAILING) \
                and mailbox.new_mail(self.s, self.store) and not held_now(self.s, self.store):
            self._post_sync()

    def _post_said(self, found: dict[str, list]) -> None:
        """What a sync found that the model is told of (`found`: each kind with its [name as said,
        item]), recorded (call in a transaction): in the archive and the host log, bounded as
        the model's time line is (`note_lines`), and owed to the model's time line."""
        for kind in sorted(found, key=_kind_order):
            for line in note_lines(kind, len(found[kind]), found[kind][:NOTES_EACH]):
                self._system_item(line)
                self._log(f"on the model's machine: {line}")
            for name, extra in found[kind]:
                self._post_owe(kind, name, extra)



    def _post_setup(self) -> None:
        """Remember completed work across interruptions, even with first-message setup."""
        begun = self.store.get(SETTING_UP)
        previous = begun if isinstance(begun, dict) else {}

        made = list(previous.get("made", []))
        moment = previous.get("moment") if made else None
        snapshot = previous.get("snapshot") if made else None
        if not begun:
            self.store.set(SETTING_UP, {"ts": self.clock(), "made": []})

        def confirmed(paths: list[str], sampled: int, files: dict | None) -> None:
            nonlocal moment, snapshot
            if moment is None:
                moment = sampled
                snapshot = dict(files, retry=bool(begun)) if files is not None else None
            made.extend(p for p in paths if p not in made)
            self.store.set(
                SETTING_UP,
                {"ts": self.clock(), "made": list(made), "moment": moment, "snapshot": snapshot},
            )

        try:
            self.post.set_up(confirmed)
        except PostNotFolder:
            if not begun:
                self.store.set(SETTING_UP, None)
            raise
        with self.store.tx():
            self.store.set(SET_UP, self.clock())
            self.store.set(SETTING_UP, None)
            self.store.set(README_LINED, True)
            if self.store.get(NOT_FOLDER):
                self.store.set(NOT_FOLDER, None)
            if f"{self.post.post_dir}/outbox" not in made and moment is not None:
                self.store.set(BEFORE, moment)
                self.store.set(BEFORE_FILES, snapshot)
            if made:
                self._system_item(SET_UP_RECORD.format(paths=", ".join(made)))
            if self.store.get(SWITCH) is not None:
                self.store.set(SWITCH, None)
        if self.toolbox.s is not self.s:
            self.toolbox.s = self.s
            self.toolbox.redescribe()
        self._log(SET_UP_LOG.format(paths=", ".join(made) or "nothing new"))
        if self.store.get(BEFORE) is not None:
            self._log(
                "the post set-up left ~/Post/outbox in place; files identified as possibly "
                "already there are held until changed"
            )

    def _post_again(self) -> None:
        """The door on the new, clean machine of a run brought back (memory_return.py), if the one
        before had it. Else a message would be listed there with no program to read it."""
        if self.post is None or not self.store.get(SET_UP):
            return
        if self.post.noter is None:
            self.post.noter = self._post_note_now
        self._post_setup()

    def _post_sync_once(self) -> None:
        self._post_young = False
        ctx = self.store.get("context_no")


        held = held_now(self.s, self.store)
        if not self.store.get(SET_UP):
            if self.s.post_setup == "first_message" and (
                    held or not mailbox.new_mail(self.s, self.store)):


                return
            self._post_setup()




        for p in ([] if held else mailbox.new_mail(self.s, self.store)):
            try:
                self._post_deliver(ctx, p)
            except (PostCalledOff, PostLinked, PostUnreachable):
                raise
            except Exception as e:


                failed = list(self.store.get(PUT_FAILED) or [])
                if p.name not in failed:
                    self.store.set(PUT_FAILED, (failed + [p.name])[-100:])
                    why = said_why(e)
                    self._log(f"the message {p.name} of the outside mailbox could not be listed "
                              f"in ~/Post/inbox (it waits outside; tried again at each sync): "
                              f"{why}")
        if not held and self.s.post_relist:
            self._post_relist()
        if not held:
            self._post_lines()
        look = self.post.look()
        if look is not None:
            if look.links:
                self._post_linked(look.links)
                return
            self._post_unlinked()
            self._post_outbox(ctx, look)

            self._post_young = look.now is not None and any(
                f.size and f.mtime is not None and 0 <= look.age_ns(f) < SETTLE_SECONDS * NS
                for f in look.files)
            self._post_young_looks = self._post_young_looks + 1 if self._post_young else 0

    def _post_relist(self) -> None:






        said = self.__dict__.setdefault("_post_relist_said", set())
        try:
            gone = self.post.missing(unread_names(self.store)) or []
        except (PostCalledOff, PostLinked, PostUnreachable):
            raise
        except Exception as e:
            gone = []
            if "" not in said:
                said.add("")
                self._log(
                    f"whether the unread messages are still listed in ~/Post/inbox could "
                    f"not be looked at (looked at again at each sync): {said_why(e)}"
                )
        for name in gone:
            try:
                self.post.place(name)
            except (PostCalledOff, PostLinked, PostUnreachable):
                raise
            except Exception as e:
                if name not in said:
                    said.add(name)
                    self._log(
                        f"the message {name}, no longer listed in ~/Post/inbox, could not "
                        f"be listed there again (tried again at each sync): "
                        f"{said_why(e)}"
                    )

    def _post_lines(self) -> None:
        """The file of each message not read holds the command that shows it, with its number now
        (one put in before it, or taken away, moves the numbers), and that of a read one nothing.
        Also for messages listed by an earlier version, whose files are empty and whose README
        says so. What fails is said once in the host log and tried again at the next sync."""
        try:
            if not self.store.get(README_LINED):
                if self.post.renew_readme() == "made":
                    self._log("~/Post/README on the model's machine is the one of now")
                self.store.set(README_LINED, True)
            unread = unread_names(self.store)
            lined = list(self.store.get(LINED) or [])
            waiting = set(unread)
            read = [name for name in lined if name not in waiting]
            if not unread and not read:
                return

            if lined != unread + read:
                self.store.set(LINED, unread + read)
            off = self.post.lines_off(unread, read)
            written = set(self.post.write_lines(off) if off else ())
            if read:
                failed = {name for name, _, _ in off} - written
                self.store.set(LINED, unread + [name for name in read if name in failed])
        except (PostCalledOff, PostLinked, PostUnreachable):
            raise
        except Exception as e:
            if not self.__dict__.get("_post_lines_said"):
                self._post_lines_said = True
                self._log(
                    "the files of the unread messages in ~/Post/inbox could not be given their "
                    f"line (tried again at each sync): {said_why(e)}"
                )

    def _post_name(self, asked: str) -> str:
        """A name for a message no other message of the host record has (`asked`, or one of its
        numbered forms _2 ... _999)."""
        taken = {d["name"] for d in delivered(self.store)}
        taken |= {v[0] for v in (self.store.get(PUTTING) or {}).values()
                  if isinstance(v, list) and v and isinstance(v[0], str)}
        if asked not in taken:
            return asked
        stem = asked[:-len(".txt")]
        for k in range(2, MAX_SUFFIX + 1):
            if f"{stem}_{k}.txt" not in taken:
                return f"{stem}_{k}.txt"
        raise PostUnavailable(f"no free name for a message sent at {stem}")

    def _post_deliver(self, ctx: Optional[int], p) -> None:
        if (files := mail_files.of_message(p)) and files.landed() is None:
            try:
                self.carrier.deliver(p)
            except GuestCalledOff as e:
                if not p.is_file():
                    return
                raise PostCalledOff("ended part way by a stop, the PC switch or an emergency stop") from e
        text, came_with = mailbox.with_files(p, p.read_text(encoding="utf-8", errors="replace"))

        putting = dict(self.store.get(PUTTING) or {})
        kept = putting.get(p.name)
        name = kept[0] if isinstance(kept, list) and kept else kept
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            name = self._post_name(inbox_name(p.name, self.s.shown_timezone, self.clock()))
            putting[p.name] = [name]
            self.store.set(PUTTING, putting)
        self.post.place(name)
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        with self.store.tx():

            item_id = self.archive.append(A.MAIL_IN, A.OWNER, text, context_no=ctx,
                                          meta={"file": p.name, "post": name, **came_with})
            kept = mailbox._keep_pictures(self.s, self.archive, p, item_id, ctx)
            mailbox.add_unread(self.store, [self.archive.get(item_id)], kept)
            mailbox.note_arrived(self.store, [item_id], told=False)
            self.store.set("mail_seen", self.store.get("mail_seen", []) + [p.name])
            self.store.set(DELIVERED, delivered(self.store) + [
                {"name": name, "asked": name, "item": item_id, "sha": sha, "ts": self.clock()}])
            putting = dict(self.store.get(PUTTING) or {})
            putting.pop(p.name, None)
            self.store.set(PUTTING, putting or None)
            self._system_item(PUT_RECORD.format(item=item_id, name=entry_of(name)))
            if self.s.post_notice:
                self._post_owe("arrived", name)
        self._log(PUT_RECORD.format(item=item_id, name=entry_of(name)))
        self._post_count += 1



    def _post_outbox(self, ctx: Optional[int], look: Look) -> None:
        """The files of ~/Post/outbox one look listed: those taken and not yet moved are moved
        (in batches; those that could not be moved, at most every STUCK_SECONDS); of
        the rest, those that are not empty, have not changed for SETTLE_SECONDS and were not
        refused as they are, at most MAX_FILES, the oldest first, are read and taken as the model's
        messages or refused, each once. A file whose name is not UTF-8 is never read, and is
        refused once, by the bytes of its name; one the listing said nothing readable of, or
        that could not be read at READ_TRIES looks, is refused once too. A listing that is
        whole lets go of what is kept of files no longer listed; one cut at OUTBOX_LOOKED, of
        those older than the oldest it listed; one find did not finish, of none; and at most
        REFUSED_MAX refused files are kept."""
        files = {_key(f.raw): f for f in look.files}
        before, snapshot = self.store.get(BEFORE), self.store.get(BEFORE_FILES)
        if isinstance(before, bool):
            before = look.legacy_cutoff(before)
            snapshot = None
            with self.store.tx():
                self.store.set(BEFORE, before)
                self.store.set(BEFORE_FILES, None)
        if look.complete:
            for t in list(self.store.get(TAKEN, []) or []):
                if t["name"] not in files:
                    self._post_drop_taken(t)
        due_stuck = (self.clock() - float(self.store.get(STUCK_TRIED) or 0) >= STUCK_SECONDS)
        moving = [t for t in self.store.get(TAKEN, []) or []
                  if t["name"] in files and (not t.get("stuck") or due_stuck)][:MOVE_BATCH]
        if moving:
            if any(t.get("stuck") for t in moving):
                self.store.set(STUCK_TRIED, self.clock())
            self._post_move(moving)
        taken = {t["name"] for t in self.store.get(TAKEN, []) or []}






        times = [f.mtime for f in look.files if f.mtime is not None]
        older = None if look.complete or look.cut_short or not times else min(times)

        def gone(key: str, mtime: int | None) -> bool:
            return key not in files and (
                look.complete or (older is not None and mtime is not None and mtime < older)
            )

        refused = _refused(self.store)
        if any(gone(r["key"], r.get("mtime")) for r in refused) or len(refused) > REFUSED_MAX:
            refused = _bounded([r for r in refused if not gone(r["key"], r.get("mtime"))], files)
            self.store.set(REFUSED, refused)
        unreadable = dict(self.store.get(UNREADABLE) or {})
        if any(gone(k, v.get("mtime")) for k, v in unreadable.items()):
            unreadable = {k: v for k, v in unreadable.items() if not gone(k, v.get("mtime"))}
            self.store.set(UNREADABLE, unreadable or None)
        if look.unnamed and look.unnamed != self.store.get("post_unnamed"):
            self.store.set("post_unnamed", look.unnamed)
            self._log(f"the listing of ~/Post/outbox on the model's machine had {look.unnamed} records "
                      f"that named no file; left alone")
        by_key = {r["key"]: r for r in refused}
        candidates, found, keep = [], {}, []
        for f in sorted(look.files, key=lambda f: (f.mtime if f.mtime is not None else 0, f.raw)):
            key = _key(f.raw)
            if key in taken:
                continue
            r = by_key.get(key)
            if why := _held_draft(f, before, snapshot):
                if r is None or not r.get("before"):
                    keep.append({"key": key, "sha": None, **f.version(), "before": True})
                    if f.size:
                        found.setdefault(f"refused:{why}", []).append([said_raw(f.raw), None])
                continue
            if f.size is None:

                if r is None:
                    keep.append({"key": key, "sha": None, "size": None, "mtime": None})
                    found.setdefault(f"refused:{WHY_UNREAD}", []).append([said_raw(f.raw), None])
                continue
            if f.size == 0 or look.now is None or look.age_ns(f) < SETTLE_SECONDS * NS:
                continue
            if r is not None and f.matches(r):
                continue
            if f.name is None:
                keep.append({"key": key, "sha": None, **f.version()})
                if r is None:
                    found.setdefault(f"refused:{WHY_NAME}", []).append([said_raw(f.raw), None])
                continue
            if f.size > self.post.max_bytes:
                sha = f"size {f.size} time {f.mtime}"
                keep.append({"key": key, "sha": sha, **f.version()})
                why = f"it is more than {self.s.read_cap_chars:,} characters"
                found.setdefault(f"refused:{why}", []).append([said_raw(f.raw), None])
                continue
            if len(candidates) < MAX_FILES:
                candidates.append(f)
        if keep:
            with self.store.tx():
                kept = {k["key"] for k in keep}
                self.store.set(REFUSED, _bounded([r for r in _refused(self.store)
                                                  if r["key"] not in kept] + keep, files))
                if found:
                    self._post_said(found)
        if not candidates:
            return
        bodies = self.post.fetch([f.raw for f in candidates])
        for f, body in zip(candidates, bodies, strict=True):
            if body is None or not body.same or not f.matches(vars(body)):
                continue
            if body.data is None:
                self._post_unreadable(f)
                continue
            self._post_take(ctx, f, body)

    def _post_unreadable(self, f: OutFile) -> None:
        """A file of ~/Post/outbox whose read did not finish (one the model's machine's user may not
        read; a read slower than READ_SECONDS): tried again at the next looks; at the
        READ_TRIES'th look with it as it is, refused once and said once."""
        key = _key(f.raw)
        unreadable = dict(self.store.get(UNREADABLE) or {})
        was = unreadable.get(key) or {}
        n = (was.get("n", 0) if f.matches(was) else 0) + 1
        if n < READ_TRIES:
            unreadable[key] = {**f.version(), "n": n}
            self.store.set(UNREADABLE, unreadable)
            return
        unreadable.pop(key, None)
        with self.store.tx():
            self.store.set(UNREADABLE, unreadable or None)
            self.store.set(
                REFUSED,
                [r for r in _refused(self.store) if r["key"] != key]
                + [{"key": key, "sha": None, **f.version()}],
            )
            self._post_said({f"refused:{WHY_UNREAD}": [[said_raw(f.raw), None]]})

    def _post_take(self, ctx: Optional[int], f: OutFile, body: Body) -> None:
        """One file of ~/Post/outbox, read: recorded as a message the model sent and put in the
        outside mailbox, then moved to ~/Post/sent; or, when it is not text or too long,
        recorded once as not sent, the model is told so, and it is left where it is. Recorded first,
        with the mark that it is taken (its sha256, size and time of change): a stop before it
        is moved moves it at the next sync without recording it again, and it is never taken
        again while it is there as it was."""
        data = body.data
        key = _key(f.raw)
        sha = hashlib.sha256(data).hexdigest()
        entry = {"key": key, "sha": sha, **f.version()}
        refused = _refused(self.store)
        others = [r for r in refused if r["key"] != key]
        if self.store.get(UNREADABLE) and key in self.store.get(UNREADABLE):
            self.store.set(UNREADABLE, {k: v for k, v in self.store.get(UNREADABLE).items()
                                        if k != key} or None)
        if any(r["key"] == key and r.get("sha") == sha for r in refused):
            self.store.set(REFUSED, others + [entry])
            return
        text, why = check_text(data, self.s.read_cap_chars)
        if text is None:
            with self.store.tx():
                self.store.set(REFUSED, others + [entry])
                self._post_said({f"refused:{why}": [[said_raw(f.raw), None]]})
            return
        beside = f"{self.post.post_dir}/outbox/{f.name}.files"
        try:
            with self._post_files(beside) as files:
                sent = self._post_record(ctx, f, body, text, files, entry, others)
        except file_carrier.NotTaken as e:
            if e.called_off:
                raise PostCalledOff("ended part way by a stop, the PC switch or an emergency stop") from e
            with self.store.tx():
                self.store.set(REFUSED, others + [entry])
                why = f"{WHY_FILE} ({said_name(e.path.rpartition('/')[2])}: {e.why})"
                self._post_said({f"refused:{why}": [[said_raw(f.raw), None]]})
            return
        if sent and files:
            self._post_files_sent(beside, files["files"])

    @contextmanager
    def _post_files(self, beside: str):
        """The files that `post send -f` put beside a text (the folder `beside`), copied here. A
        text without any needs no more than the shell."""
        if not self.s.sends_files or not self.post.is_folder(beside):
            yield {}
            return
        if self.carrier is None:
            raise file_carrier.NotTaken(beside, file_carrier.NOT_READ)
        guest = self.carrier.guest
        most = mail_files.MAX_OUT
        try:
            names = guest.beside(beside, most)
        except (GuestRefused, GuestUnavailable) as e:
            off = isinstance(e, GuestCalledOff)
            raise file_carrier.NotTaken(beside, file_carrier.NOT_READ, off) from None
        if len(names) > most:
            raise file_carrier.NotTaken(names[most], f"at most {most} files go with one message")
        if not names:
            yield {}
            return
        with file_carrier.taken_out(self.s, guest, [f"{beside}/{name}" for name in names]) as files:

            rows = [{**row, "path": n} for row, n in zip(files["files"], names, strict=True)]
            yield {**files, "files": rows}

    def _post_files_sent(self, beside: str, files: list[dict]) -> None:
        """The copies `post send` made go once they are here. What fails leaves them there."""
        self._post_note_now([
            {"path": f"{beside}/{row['path']}", "type": "f", "sha256": row["sha256"], "events": ["deleted"],
             "k": "sent-file"} for row in files])
        with suppress(GuestUnavailable, GuestRefused):
            self.carrier.guest.forget(beside)

    def _post_record(self, ctx: Optional[int], f: OutFile, body: Body, text: str, files: dict,
                     entry: dict, others: list[dict]) -> bool:
        """A text of ~/Post/outbox that is sent: recorded, put in the outside mailbox and moved.
        False: it could not be put there."""
        key, sha = entry["key"], entry["sha"]
        stamp = self.clock()
        taken = {"name": key, "sha": sha, "size": body.size, "mtime": body.mtime}
        kept, came_with = mail_files.sent(text, files)
        with self.store.tx():

            item_id = self.archive.append(A.MAIL_OUT, A.SELF, kept, context_no=ctx,
                                          meta={"post": key, **came_with})
            mailbox.mark_unposted(self.store, item_id, stamp)
            self.store.set(TAKEN, list(self.store.get(TAKEN, []) or []) + [taken])
        try:
            mailbox.post_from_him(self.s, text, item_id, stamp)
        except OSError as e:
            host_log(self.s.host_log_path, f"the message in item {item_id} could not be put in "
                                           f"the outbox: {e}")
            with self.store.tx():
                mailbox.mark_posted(self.store, item_id)

                self.store.set(TAKEN, [t for t in self.store.get(TAKEN, []) or []
                                       if t != taken])
                self.store.set(REFUSED, others + [entry])
                self._post_said({"notposted": [[said_raw(f.raw), item_id]]})
            return False
        mailbox.mark_posted(self.store, item_id)
        self._log(f"{in_outbox(said_raw(f.raw))} was taken as the model's message, item {item_id}")
        self._post_move([taken])
        return True

    def _post_move(self, moving: list[dict]) -> None:
        """Move files taken as the model's messages to ~/Post/sent, in batches. Each stays marked
        as taken until it is moved, or is no longer there as it was taken: never taken a
        second time. One whose read did not finish is tried again at the next sync; one that
        could not be moved, at most every STUCK_SECONDS."""
        outcomes = self.post.move_many([(t["name"].encode("utf-8"), t["sha"], t.get("size"),
                                         t.get("mtime")) for t in moving])
        for taken, outcome in zip(moving, outcomes):
            if outcome == "busy":
                continue
            if outcome == "stuck":
                if not taken.get("stuck"):
                    self._log(f"{in_outbox(said_name(taken['name']))} was taken as the model's "
                              f"message and could not be moved to ~/Post/sent; it is not taken "
                              f"again, and the move is tried again every "
                              f"{STUCK_SECONDS // 60} minutes")
                    self.store.set(TAKEN, [dict(t, stuck=True) if t == taken else t
                                           for t in self.store.get(TAKEN, []) or []])
                    self.store.set(STUCK_TRIED, self.clock())
                continue
            if outcome == "gone":
                self._log(f"{in_outbox(said_name(taken['name']))} was not moved to "
                          f"~/Post/sent: it is gone or changed")
            self._post_drop_taken(taken)

    def _post_drop_taken(self, taken: dict) -> None:
        self.store.set(TAKEN, [t for t in self.store.get(TAKEN, []) or []
                               if not (t["name"] == taken["name"] and t["sha"] == taken["sha"])])

    def _post_due(self, now: float) -> bool:
        """While the model waits: a sync when a message waits outside (and is not held: held_now),
        at least every SYNC_SECONDS (with the wait's poll, at least once a minute), and once a
        file of ~/Post/outbox the last look found too new can have settled (_post_settles)."""
        settles = self._post_settles()
        return (bool(mailbox.new_mail(self.s, self.store)) and not held_now(self.s, self.store)) \
            or self._post_last is None or now - self._post_last >= SYNC_SECONDS \
            or (settles is not None and now >= settles)

    def _post_settles(self) -> Optional[float]:
        """When a file of ~/Post/outbox that the last look left because it had only just changed
        can have settled; None where there is none, or where SETTLE_LOOKS looks in a row found
        one (a file written on and on is left to the looks every SYNC_SECONDS). Without this a
        message sent just before a pause lay there for two polls, 40 seconds."""
        if not self._post_young or self._post_last is None \
                or self._post_young_looks >= SETTLE_LOOKS:
            return None
        return self._post_last + SETTLE_SECONDS



    _post_service: Optional[threading.Thread] = None
    _post_service_done: Optional[threading.Event] = None

    def _post_service_start(self) -> None:
        """Start answering the requests of post read (`run`, once the start is done): a thread of
        its own, which nothing ever waits for. It answers through a gentle stop (a shell call of
        the model's that runs post read finishes, as the gentle stop lets it), and ends at the
        shutdown's first act (`_post_service_end`); a command of it under way on the model's machine is
        ended at once then, and by a stop at once, the PC switch or an emergency stop
        (`_post_service_off`)."""
        if self.post is None or self._post_service is not None:
            return
        done = threading.Event()
        self._post_service_done = done
        self._post_service = threading.Thread(target=self._post_serving, args=(done,),
                                              name="post-requests", daemon=True)
        self._post_service.start()

    def _post_service_end(self) -> None:
        """No request is answered from now on (the shutdown's first act; never waits)."""
        if self._post_service_done is not None:
            self._post_service_done.set()

    def _post_service_off(self, done: threading.Event) -> bool:
        """Whether the requests' thread may run no command now (and one under way is ended):
        the shutdown has begun (`done`), a stop at once or an emergency stop, or the PC switch.
        Not a gentle stop by itself: until the shutdown, a shell call of the model's that the gentle
        stop lets finish is answered. Anything not known is taken as "off"."""
        if done.is_set() or getattr(self, "_cut_now", False):
            return True
        try:
            return bool(self.control.pc_in_use() or self.control.emergency())
        except Exception:
            return True

    def _post_service_machine(self, off: Callable[[], bool]) -> PostMachine:
        """The commands of the requests' thread: the sync's own, with `off` as their stop."""
        return PostMachine(self.post.shell, root=self.post.root, home=self.post.home,
                           max_chars=self.post.max_chars, zone=self.post.zone, stop=off,
                           gate=self.post.gate, noter=self._post_note_now,
                           crossing=self.post.crossing, says_read=self.post.says_read)

    def _post_serving(self, done: threading.Event) -> None:
        """The requests' thread: `_post_serve_once` again and again, with a connection to the
        life's database of its own, until `done`. Never raises; what fails is said once in the
        host log and tried again after SERVE_RETRY."""
        from .store import Store

        def off() -> bool:
            return self._post_service_off(done)
        machine = self._post_service_machine(off)
        store = None
        failing = False
        try:
            while not done.is_set():
                pause = True
                try:
                    if store is None:
                        store = Store(self.s.db_path, clock=self.clock)
                    answered = self._post_serve_once(store, machine, off)
                    pause = answered is None
                    if (
                        failing
                        and answered is not None
                        and not self._post_gap
                        and not self._post_gone
                    ):
                        failing = False
                        self._log(
                            "the answers to post read go through again"
                            if answered
                            else "requests of post read can be checked again"
                        )
                except PostCalledOff:
                    pass
                except Exception as e:
                    if not failing:
                        failing = True
                        self._log(f"the answers to post read did not go through (tried again "
                                  f"every {SERVE_RETRY:.0f} seconds): {said_why(e)}")
                if pause:
                    done.wait(SERVE_RETRY if failing else STUCK_RETRY if self._post_stuck
                              else self._post_gap or SERVE_PAUSE)
        finally:
            if store is not None:
                try:
                    store.close()
                except Exception:
                    pass

    def _post_serve_once(self, store, machine: PostMachine, off: Callable[[], bool],
                         seconds: int = SERVE_SECONDS) -> Optional[int]:
        """One look in ~/Post/requests (at most SERVE_SECONDS, ended at once by `off`; one look
        only while pictures are owed), an answer to each request found: the text of a message
        of the host record, or nothing; then a few pieces of the pictures owed
        (`_post_write_pictures`). None when nothing may be answered now (the door not set up,
        no context open, the model's context in its last stage, `off`), ~/Post could not be entered, or
        a look found requests and none could be answered (and no picture is owed); else how
        many were answered with a text."""
        self._post_stuck = False
        if off() or not store.get(SET_UP) or store.get("context_no") is None \
                or held_now(self.s, store, answers=True):
            return None
        try:
            owed = self._post_pictures_due(store)
            answered = self._post_answer_requests(store, machine, off, 0 if owed else seconds)
            if self._post_pictures_due(store) and not off() \
                    and store.get("context_no") is not None \
                    and not held_now(self.s, store, answers=True):
                self._post_write_pictures(store, machine, off)
                if self._post_pictures_due(store):
                    return answered or 0
            return answered
        finally:
            if machine.wrote and self.post is not None:

                self.post.add_wrote(machine.take_wrote())

    _post_stuck = False
    _post_gone: tuple = ()
    _post_stuck_said: tuple = ()
    _post_gap = 0.0

    def _post_answer_requests(self, store, machine: PostMachine, off: Callable[[], bool],
                              seconds: int) -> Optional[int]:
        found = machine.wait_requests(seconds)
        self._post_entered(store, found is not None)
        if found is None:
            return None
        answered = 0
        gone = set()
        for rid, raw in found:
            if off() or store.get("context_no") is None \
                    or held_now(self.s, store, answers=True):
                return None
            if raw is None:
                gone.add(rid)
                continue
            d = self._post_asked_for(store, raw)
            if d is None:
                if machine.refuse(rid) == "refused":
                    self._post_request_odd(store, raw)
                else:
                    gone.add(rid)
                continue
            if self._post_reply(store, machine, rid, raw, d):
                answered += 1
            else:
                gone.add(rid)
        self._post_stalled(gone if len(gone) == len(found) else set())
        return None if found and not answered else answered

    def _post_stalled(self, gone: set[str]) -> None:
        """Back off across consecutive failed batches, including disjoint rotations.
        Name only requests seen failing more than once in the current run of failures."""
        self._post_stuck = bool(gone and self._post_gone)
        if not gone:
            self._post_gone = ()
            return
        repeated = gone.intersection(self._post_gone)

        self._post_gone = (self._post_gone + tuple(sorted(gone - repeated)))[:100]
        new = sorted(repeated.difference(self._post_stuck_said))
        if new:
            self._post_stuck_said = (self._post_stuck_said + tuple(new))[-100:]
            self._log(
                "a request in ~/Post/requests on the model's machine could not be taken up "
                f"on repeated checks ({', '.join(r + '.request' for r in new)}); "
                f"after repeated failed batches the retry wait is {STUCK_RETRY:.0f} seconds"
            )

    def _post_reply(self, store, machine: PostMachine, rid: str, raw: bytes, d: dict) -> bool:
        text, files = self._post_message_of(store, d)
        try:
            pictures = [
                (k, kind, *facts)
                for k, kind, path in files
                if (facts := self._post_picture_facts(path)) is not None
            ]
        except OSError:

            return False
        mailbox.note_fetched(store, d["item"], text)
        result = machine.answer(
            rid,
            text,
            [(k, kind, size) for k, kind, size, _ in pictures],
            entry=entry_of(d["name"]),
            request=raw,
        )
        if result != "handed":
            return False
        self._post_record_read(store, d, pictures)
        return True

    def _post_entered(self, store, entered: bool) -> None:
        """Whether the look just made could enter ~/Post. While it cannot, a look ends at once,
        so the pause after it grows from SERVE_PAUSE to SERVE_RETRY (well within the ANSWER_WAIT
        of a post read made once it can); the first that can ends the pauses. Said to the owner
        once when it begins and once when it ends, whatever stops in between (NOT_ENTERED); in the
        host log at most once in FLIP_QUIET seconds (`_post_flip`)."""
        self._post_gap = 0.0 if entered else min(2 * self._post_gap or SERVE_PAUSE, SERVE_RETRY)
        if entered == bool(store.get(NOT_ENTERED)):
            self._post_flip("entered", not entered,
                            "~/Post on the model's machine can be entered again; requests of post "
                            "read are looked for as before" if entered else NOT_ENTERED_WORDS)
            store.set(NOT_ENTERED, None if entered else True)
        elif not entered:
            self._post_flip("entered", None)



    _post_pictures_after = 0.0
    _post_pictures_said: tuple = ()

    @property
    def _post_source_delays(self) -> dict:
        return self.__dict__.setdefault("_post_source_delays_by_key", {})

    def _post_pictures_due(self, store) -> list[dict]:
        """Machine errors defer all pictures. Read errors defer only their source."""
        now = time.monotonic()
        if now < self._post_pictures_after:
            return []
        delays = self._post_source_delays
        for key in [key for key, retry in delays.items() if retry <= now]:
            del delays[key]
        return [o for o in store.get(PICTURES_OWED) or [] if (o["name"], o["k"]) not in delays]

    def _post_set_owed(self, store, change: Callable[[list[dict]], list[dict]]) -> None:
        with store.tx():
            store.set(PICTURES_OWED, change(list(store.get(PICTURES_OWED) or [])) or None)

    def _post_forget_picture(self, store, key: tuple) -> None:
        self._post_set_owed(store, lambda owed: [x for x in owed if (x["name"], x["k"]) != key])

    def _post_picture_retry(self, o: dict, error: Exception, *, source: bool) -> None:
        key = (o["name"], o["k"])
        retry = time.monotonic() + PICTURE_RETRY
        if source:
            self._post_source_delays[key] = retry
        else:
            self._post_pictures_after = retry
        if key not in self._post_pictures_said:
            self._post_pictures_said = (self._post_pictures_said + (key,))[-100:]
            self._log(
                f"picture {o['k']} of the message in item {o['item']} could not "
                f"be written in ~/Post/read yet (tried again every "
                f"{PICTURE_RETRY:.0f} seconds): {said_why(error)}"
            )

    def _post_write_pictures(self, store, machine: PostMachine, off: Callable[[], bool]) -> None:
        """Write pieces of the pictures owed, oldest first, at most PICTURE_STEPS commands, and
        keep in the store how far each got: a stop, the PC switch or a failure part way loses
        nothing, and the next pass (after a restart too) goes on from there. A write that did
        not go through is said once in the host log and tried again after PICTURE_RETRY; a
        picture whose file in the life's folder is gone or changed, or that had to be begun
        again PICTURE_AGAIN times, is given up and said so."""
        steps = PICTURE_STEPS
        for o in self._post_pictures_due(store)[:PICTURE_STEPS]:
            if steps <= 0 or off():
                return
            key = (o["name"], o["k"])
            try:
                data = self._post_picture_bytes(store, o)
            except OSError as e:
                self._post_picture_retry(o, e, source=True)
                continue
            if data is None:
                self._post_forget_picture(store, key)
                self._log(
                    f"picture {o['k']} of the message in item {o['item']} was not written "
                    "in ~/Post/read: its file in the life's folder is gone or changed"
                )
                continue
            try:
                nxt, ran = machine.put_picture(
                    entry_of(o["name"]),
                    o["k"],
                    o["kind"],
                    data,
                    start=int(o.get("next") or 0),
                    steps=steps,
                )
            except PostCalledOff:
                raise
            except (PostUnavailable, OSError) as e:
                self._post_picture_retry(o, e, source=False)
                return
            steps -= ran

            again = int(o.get("again") or 0) + (1 if nxt == 0 else 0)
            if nxt is None:
                self._post_forget_picture(store, key)
                self._post_pictures_kept.pop((o["item"], o["k"]), None)
            elif again >= PICTURE_AGAIN:
                self._post_forget_picture(store, key)
                self._post_pictures_kept.pop((o["item"], o["k"]), None)
                self._log(f"picture {o['k']} of the message in item {o['item']} was not written "
                          f"in ~/Post/read: what was written of it on the model's machine was changed "
                          f"{again} times before it was whole")
            else:
                self._post_set_owed(store, lambda owed: [
                    dict(x, next=nxt, again=again) if (x["name"], x["k"]) == key else x
                    for x in owed])

    _post_pictures_kept_: Optional[dict] = None

    @property
    def _post_pictures_kept(self) -> dict:
        """The bytes of pictures being written, read once from the life's folder (the requests'
        thread alone uses them)."""
        if self._post_pictures_kept_ is None:
            self._post_pictures_kept_ = {}
        return self._post_pictures_kept_

    def _post_picture_bytes(self, store, o: dict) -> Optional[bytes]:
        """The bytes of an owed picture, as the life's files have them; None when its file is
        gone or no longer the one handed (its sha256)."""
        key = (o["item"], o["k"])
        data = self._post_pictures_kept.get(key)
        if data is None:
            for k, kind, path in self._post_message_of(store, {"item": o["item"]})[1]:
                if k == o["k"] and kind == o["kind"]:
                    try:
                        data = path.read_bytes()
                    except FileNotFoundError:
                        return None
                    break
            if data is None or hashlib.sha256(data).hexdigest() != o["sha"]:
                return None
            self._post_pictures_kept[key] = data
        return data

    @staticmethod
    def _post_asked_for(store, raw: bytes) -> Optional[dict]:
        """The message of the host record a request asks for: its contents must be exactly the
        name a message is listed under (ENTRY_SHAPE), with or without a new line after it, and
        that name must be one the harness listed. Else None."""
        try:
            text = raw.decode("ascii")
        except UnicodeDecodeError:
            return None
        if text.endswith("\n"):
            text = text[:-1]
        if not _ENTRY.fullmatch(text):
            return None
        for d in delivered(store):
            if d["name"] == text + ".txt":
                return d
        return None

    def _post_request_odd(self, store, raw: bytes) -> None:
        """A request answered with nothing: said in the host log, the first and every hundredth
        (escaped: said_raw); nothing of it is shown to the model or kept beyond its count."""
        n = int(store.get(REQUESTS_ODD) or 0) + 1
        store.set(REQUESTS_ODD, n)
        if n == 1 or n % 100 == 0:
            self._log(f"a request in ~/Post/requests on the model's machine asked for no message listed "
                      f"there (answered with nothing; {n:,} so far): {said_raw(raw)}")

    def _post_message_of(self, store, d: dict) -> tuple[str, list[tuple[int, str, Path]]]:
        """A message's text, from the archive (never from the model's machine), and its pictures, as
        the life's files have them: (number, "png" or "jpg", the file; not read here)."""
        row = store.db.execute("SELECT text FROM items WHERE id=?", (d["item"],)).fetchone()
        text = row[0] if row is not None else ""
        pictures = []
        for (meta,) in store.db.execute(
                "SELECT meta FROM items WHERE kind=? AND json_extract(meta, '$.mail_item')=? "
                "ORDER BY id", (A.PICTURE, d["item"])):
            try:
                m = json.loads(meta)
                path = Path(m["file"])
                kind = {".png": "png", ".jpg": "jpg", ".jpeg": "jpg"}.get(path.suffix.lower())
                if kind is not None:
                    pictures.append((int(m.get("n") or len(pictures) + 1), kind, path))
            except (ValueError, KeyError, TypeError):
                continue
        return text, pictures

    _post_picture_shas: Optional[dict] = None

    def _post_picture_facts(self, path: Path) -> Optional[tuple[int, str]]:
        """A picture's size and sha256, its file read and hashed once for each size and time of
        change it has (a picture is up to 10 MB, and a message has up to 4: a request made again
        reads none of them); None for a missing file. Other read errors leave the request
        pending. The requests' thread alone."""
        try:
            st = path.stat()
        except FileNotFoundError:
            return None
        key = (str(path), st.st_size, st.st_mtime_ns)
        if self._post_picture_shas is None:
            self._post_picture_shas = {}
        known = self._post_picture_shas
        if key not in known:
            try:
                data = path.read_bytes()
            except FileNotFoundError:
                return None
            while len(known) >= PICTURE_SHAS_KEPT:
                known.pop(next(iter(known)))
            known[key] = (len(data), hashlib.sha256(data).hexdigest())
        return known[key]

    def _post_record_read(self, store, d: dict,
                          pictures: list[tuple[int, str, int, str]] = ()) -> bool:
        """The message `d` was handed to post read: recorded as read, by the harness's own act
        (in one transaction): in the host record (READ), no longer hidden (as read_mail's are
        once shown), and in the archive. Once per message: False when it was read before.
        Every fetch records its pictures (number, kind, size, sha256) in the same
        transaction. They stay owed (PICTURES_OWED) until written in ~/Post/read."""
        with store.tx():
            if pictures:
                owed = list(store.get(PICTURES_OWED) or [])
                have = {(o["name"], o["k"]) for o in owed}
                owed += [{"name": d["name"], "item": d["item"], "k": k, "kind": kind,
                          "size": size, "sha": sha, "next": 0, "again": 0}
                         for k, kind, size, sha in pictures if (d["name"], k) not in have]
                store.set(PICTURES_OWED, owed)
            done = set(store.get(READ, []) or [])
            if d["name"] in done:
                return False
            done.add(d["name"])
            store.set(READ, sorted(done))
            if d["item"] in mailbox.hidden_items(store):
                mailbox.mark_opened(store, d["item"])
            ctx = store.get("context_no")
            A.Archive(store).append(A.SYSTEM, A.HARNESS, READ_RECORD.format(item=d["item"]),
                                    context_no=ctx, searchable=False)
        self._log(READ_RECORD.format(item=d["item"]))
        return True


def his_home(s) -> str:
    return f"/home/{s.vm_user or 'user'}"
