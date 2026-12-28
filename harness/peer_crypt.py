"""What two harnesses seal for each other, so that the relay between them cannot read it, change it
or make it up. All of the cryptography is libsodium's, through PyNaCl; nothing here is a method of
its own.

Each connection has fresh keys on both sides: one pair to seal with (Box: X25519, XSalsa20,
Poly1305) and one to sign with (Ed25519). A message is signed together with the connection, the
direction and both sides' keys, so that it can be used nowhere else, filled up to a multiple of
PAD bytes, so that its size says little, and then sealed. Its number and its id are inside.

The invitation carries the inviter's public keys and a secret that the relay never gets. The
answer to it is sealed with that secret, so the relay cannot put itself in the place of the one who
was invited. Someone who got hold of the invitation itself could: that is what the short code is for,
which both owners see and compare before the inviter approves (`code`).

Not protected: the relay sees who connects when and from which address, how many messages go each
way and about how long they are. There is no forward secrecy inside one connection: whoever gets a
side's keys from its PC can open what they recorded of it before. Ending the connection deletes them.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
from dataclasses import dataclass

VERSIONS = (1,)
INVITATION = "PHLINK1-"
ENVELOPE, HELLO = b"PHL1", b"PHLH"
PAD = 1024
KEY_BYTES = 32
SIGNATURE_BYTES = 64
LONGEST_INVITATION = 2000
_ABOUT = b"persistence-harness link 1\0"
_CODE_LETTERS = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_HEX32 = re.compile(r"[0-9a-f]{32}")


class NotUsable(ValueError):
    """The words are for the owner."""


class NotGenuine(Exception):
    """It was not made by the other side of this connection for this side, or was changed."""


def missing() -> str:
    """Why nothing can be sealed on this PC, or ""."""
    try:
        import nacl.public  # noqa: F401
    except ImportError:
        return (
            "This copy of the program has no encryption library (PyNaCl), so it cannot be connected"
            " to another AI. Update the program. If it runs from its source, close it, delete the"
            " folder .venv in it and run from-source\\get-python.cmd again."
        )
    return ""


@dataclass(frozen=True)
class Keys:
    """One side's own keys for one connection."""

    box: bytes
    sign: bytes

    @classmethod
    def new(cls) -> Keys:
        from nacl.public import PrivateKey
        from nacl.signing import SigningKey

        return cls(bytes(PrivateKey.generate()), bytes(SigningKey.generate()))

    @property
    def public(self) -> Public:
        from nacl.public import PrivateKey
        from nacl.signing import SigningKey

        return Public(
            bytes(PrivateKey(self.box).public_key), bytes(SigningKey(self.sign).verify_key)
        )


@dataclass(frozen=True)
class Public:
    """One side's public keys."""

    box: bytes
    sign: bytes


@dataclass(frozen=True)
class Invitation:
    relay: str
    room: str
    join: str
    secret: bytes
    inviter: Public
    until: float

    def text(self) -> str:
        said = {
            "u": self.relay,
            "r": self.room,
            "j": self.join,
            "k": _b64(self.secret),
            "b": _b64(self.inviter.box),
            "s": _b64(self.inviter.sign),
            "e": int(self.until),
        }
        raw = json.dumps(said, separators=(",", ":")).encode()
        return INVITATION + _b64(hashlib.sha256(raw).digest()[:4] + raw)


def read_invitation(text: object) -> Invitation:
    """As it was copied: line breaks and spaces that a mail put into it do no harm."""
    from .cloud import ConnectionProblem, address

    said = "".join(text.split()) if type(text) is str and len(text) < 2 * LONGEST_INVITATION else ""
    broken = NotUsable("This is not a whole invitation. Copy it again, from its first letter to its last.")
    if not said.startswith(INVITATION) or len(said) > LONGEST_INVITATION:
        raise broken
    try:
        whole = _unb64(said[len(INVITATION) :])
        raw = whole[4:]
        if hashlib.sha256(raw).digest()[:4] != whole[:4]:
            raise broken
        got = json.loads(raw)
        made = Invitation(
            address(got["u"]),
            got["r"],
            got["j"],
            _unb64(got["k"]),
            Public(_unb64(got["b"]), _unb64(got["s"])),
            float(got["e"]),
        )
        sizes = {len(made.secret), len(made.inviter.box), len(made.inviter.sign)}
        if sizes != {KEY_BYTES} or not _HEX32.fullmatch(made.room):
            raise broken
        if not re.fullmatch(r"[\w-]{20,100}", made.join, re.A):
            raise broken
    except ConnectionProblem:
        raise NotUsable("The address of the relay in this invitation cannot be used.") from None
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
        raise broken from None
    return made


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    """What the relay keeps in place of the token."""
    return hashlib.sha256(token.encode()).hexdigest()


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    if not re.fullmatch(r"[\w-]*", text, re.A):
        raise ValueError("not base64")
    return base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)


def code(room: str, inviter: Public, invited: Public) -> str:
    """The same on both pages if and only if both hold each other's true keys. 60 bits: nobody
    can look for other keys that give the same one."""
    raw = hashlib.sha256(
        _ABOUT + b"code\0" + room.encode() + inviter.box + inviter.sign + invited.box + invited.sign
    ).digest()
    number = int.from_bytes(raw[:8]) >> 4
    letters = "".join(_CODE_LETTERS[(number >> 5 * k) & 31] for k in reversed(range(12)))
    return "-".join(letters[k : k + 4] for k in range(0, 12, 4))


def _signed(what: bytes, room: str, sender: Public, to: Public, payload: bytes) -> bytes:
    """All that a signature stands for. Every part before the payload has a fixed length."""
    return _ABOUT + what + room.encode() + sender.box + sender.sign + to.box + to.sign + payload


def _load(raw: bytes) -> dict:
    try:
        said = json.loads(raw)
    except (ValueError, RecursionError):
        raise NotGenuine("not to be read") from None
    if type(said) is not dict:
        raise NotGenuine("not to be read")
    return said


class Seal:
    """Seals for the other side of one connection and opens what it sealed."""

    def __init__(self, room: str, mine: Keys, theirs: Public):
        from nacl.exceptions import CryptoError
        from nacl.public import Box, PrivateKey, PublicKey
        from nacl.signing import SigningKey, VerifyKey

        self._bad = (CryptoError, ValueError, TypeError)
        self.room, self.mine, self.theirs = room, mine.public, theirs
        try:
            self._box = Box(PrivateKey(mine.box), PublicKey(theirs.box))
            self._sign, self._verify = SigningKey(mine.sign), VerifyKey(theirs.sign)
        except self._bad:
            raise NotGenuine("keys that cannot be used") from None

    def seal(self, said: dict) -> bytes:
        from nacl.bindings import sodium_pad

        payload = json.dumps(said, ensure_ascii=False, separators=(",", ":")).encode()
        about = _signed(b"message\0", self.room, self.mine, self.theirs, payload)
        signature = self._sign.sign(about).signature
        return ENVELOPE + bytes(self._box.encrypt(sodium_pad(signature + payload, PAD)))

    def open(self, envelope: bytes) -> dict:
        """NotGenuine for anything the other side did not make for this side."""
        from nacl.bindings import sodium_unpad

        if not envelope.startswith(ENVELOPE):
            raise NotGenuine("not a message")
        try:
            whole = sodium_unpad(self._box.decrypt(envelope[len(ENVELOPE) :]), PAD)
            signature, payload = whole[:SIGNATURE_BYTES], whole[SIGNATURE_BYTES:]
            about = _signed(b"message\0", self.room, self.theirs, self.mine, payload)
            self._verify.verify(about, signature)
        except self._bad:
            raise NotGenuine("not sealed or not signed by the other side") from None
        return _load(payload)


def hello(invitation: Invitation, mine: Keys, said: dict) -> bytes:
    """The answer to an invitation: this side's public keys, sealed with the invitation's secret and
    signed with the very key that it names."""
    from nacl.bindings import sodium_pad
    from nacl.secret import SecretBox
    from nacl.signing import SigningKey

    me = mine.public
    payload = json.dumps(said | {"box": _b64(me.box), "sign": _b64(me.sign)}).encode()
    about = _signed(b"hello\0", invitation.room, me, invitation.inviter, payload)
    signature = SigningKey(mine.sign).sign(about).signature
    return HELLO + bytes(SecretBox(invitation.secret).encrypt(sodium_pad(signature + payload, PAD)))


def open_hello(raw: bytes, room: str, secret: bytes, mine: Keys) -> tuple[Public, dict]:
    from nacl.bindings import sodium_unpad
    from nacl.exceptions import CryptoError
    from nacl.secret import SecretBox
    from nacl.signing import VerifyKey

    if not raw.startswith(HELLO):
        raise NotGenuine("not an answer to an invitation")
    try:
        whole = sodium_unpad(SecretBox(secret).decrypt(raw[len(HELLO) :]), PAD)
        signature, payload = whole[:SIGNATURE_BYTES], whole[SIGNATURE_BYTES:]
        said = _load(payload)
        theirs = Public(_unb64(said["box"]), _unb64(said["sign"]))
        if theirs == mine.public or theirs.box == mine.public.box:
            raise NotGenuine("this side's own keys")
        about = _signed(b"hello\0", room, theirs, mine.public, payload)
        VerifyKey(theirs.sign).verify(about, signature)
        Seal(room, mine, theirs)
    except (CryptoError, ValueError, TypeError, KeyError):
        raise NotGenuine("not made with this invitation") from None
    return theirs, said
