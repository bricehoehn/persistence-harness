"""Tells a paired device with a closed page that there is something new, by the push service of its
browser's maker (Apple, Google, Mozilla, Microsoft).

What that service gets: an empty message. No text, no name, no kind, not even an encrypted one: the
device asks this PC itself, through Tailscale, what it is about (/api/notices/last). It learns that
the installation with this public key told this device something at this time, how urgent it was,
and this PC's address on the internet, as every website does. The page's address says nothing more.

Who may send: whoever has the private key (host\\notices.json, in a folder for this user alone) and
the address the browser gave. The worst either could do is to wake the device for nothing.

The signature (RFC 8292, ES256) is made by Windows itself (bcrypt.dll)."""

import base64
import ctypes
import hashlib
import http.client
import json
import re
import ssl
import time
from ctypes import wintypes
from urllib.parse import urlsplit


SERVICES = re.compile(
    r"(?:fcm\.googleapis\.com|(?:[a-z0-9-]+\.)*push\.apple\.com"
    r"|(?:[a-z0-9-]+\.)*push\.services\.mozilla\.com|(?:[a-z0-9-]+\.)*notify\.windows\.com)"
)
ADDRESS = 1024
KEPT = 24 * 3600
VALID = 12 * 3600
SECONDS = 20.0
PRIVATE, _PRIVATE_MAGIC = "ECCPRIVATEBLOB", b"ECS2"
SIZE = 32


class PushError(Exception):
    """The message did not go out. `gone`: this device's address will never work again."""

    def __init__(self, words: str, gone: bool = False):
        super().__init__(words)
        self.gone = gone


def text_of(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def raw_of(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def usable(address) -> bool:
    """Whether this is an address of one of the services."""
    if type(address) is not str or not re.fullmatch(r"https://[!-~]{1,%d}" % ADDRESS, address):
        return False
    try:
        at = urlsplit(address)
        return at.netloc == at.hostname and bool(SERVICES.fullmatch(at.hostname or ""))
    except ValueError:
        return False





class _Keys:
    """Windows' own signatures over the curve P-256."""

    def __init__(self):
        self._api = api = ctypes.WinDLL("bcrypt")
        handle, some, size = ctypes.c_void_p, ctypes.c_char_p, wintypes.ULONG
        out, count = ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.ULONG)
        for name, *kinds in (
            ("OpenAlgorithmProvider", out, wintypes.LPCWSTR, wintypes.LPCWSTR, size),
            ("CloseAlgorithmProvider", handle, size),
            ("GenerateKeyPair", handle, out, size, size),
            ("FinalizeKeyPair", handle, size),
            ("ExportKey", handle, handle, wintypes.LPCWSTR, some, size, count, size),
            ("ImportKeyPair", handle, handle, wintypes.LPCWSTR, out, some, size, size),
            ("SignHash", handle, handle, some, size, some, size, count, size),
            ("DestroyKey", handle),
        ):
            call = getattr(api, f"BCrypt{name}")
            call.argtypes, call.restype = kinds, ctypes.c_ulong
        self._kind = ctypes.c_void_p()
        self._do("OpenAlgorithmProvider", ctypes.byref(self._kind), "ECDSA_P256", None, 0)

    def _do(self, name: str, *given) -> None:
        if status := getattr(self._api, f"BCrypt{name}")(*given):
            raise OSError(f"Windows could not do {name}: {status:#x}")

    def new(self) -> bytes:
        key, blob, size = ctypes.c_void_p(), ctypes.create_string_buffer(256), wintypes.ULONG()
        self._do("GenerateKeyPair", self._kind, ctypes.byref(key), 256, 0)
        try:
            self._do("FinalizeKeyPair", key, 0)
            self._do("ExportKey", key, None, PRIVATE, blob, len(blob), ctypes.byref(size), 0)
        finally:
            self._api.BCryptDestroyKey(key)
        return blob.raw[: size.value]

    def sign(self, private: bytes, digest: bytes) -> bytes:
        key, made, size = ctypes.c_void_p(), ctypes.create_string_buffer(64), wintypes.ULONG()
        given = (None, PRIVATE, ctypes.byref(key), private, len(private), 0)
        self._do("ImportKeyPair", self._kind, *given)
        try:
            signed = (None, digest, len(digest), made, len(made), ctypes.byref(size), 0)
            self._do("SignHash", key, *signed)
        finally:
            self._api.BCryptDestroyKey(key)
        return made.raw[: size.value]

    def close(self) -> None:
        self._api.BCryptCloseAlgorithmProvider(self._kind, 0)


def _with(act):
    keys = _Keys()
    try:
        return act(keys)
    finally:
        keys.close()


def new_key() -> str:
    """The private key of this installation, as it is kept."""
    return text_of(_with(_Keys.new))


def good_key(kept) -> bool:
    try:
        raw = raw_of(kept)
    except (TypeError, ValueError):
        return False
    head = _PRIVATE_MAGIC + SIZE.to_bytes(4, "little")
    return raw.startswith(head) and len(raw) == len(head) + 3 * SIZE


def public_key(kept: str) -> str:
    """What the browser is given (applicationServerKey): the point, not compressed."""
    return text_of(b"\x04" + raw_of(kept)[8 : 8 + 2 * SIZE])


def signed(kept: str, address: str, contact: str, now: float) -> str:
    """The header by which the service knows that the message comes from the key it was told of."""
    at = urlsplit(address)
    said = {"aud": f"https://{at.netloc}", "exp": int(now) + VALID, "sub": contact}
    parts = ({"typ": "JWT", "alg": "ES256"}, said)
    text = ".".join(text_of(json.dumps(one, separators=(",", ":")).encode()) for one in parts)
    digest = hashlib.sha256(text.encode()).digest()
    signature = _with(lambda keys: keys.sign(raw_of(kept), digest))
    return f"vapid t={text}.{text_of(signature)}, k={public_key(kept)}"





def send(kept: str, address: str, contact: str, *, urgent: bool, line=None) -> None:
    """One empty message. `line(host)`: the connection, for the checks."""
    if not usable(address):
        raise PushError("not an address of a push service", gone=True)
    at = urlsplit(address)
    connect = line or (
        lambda host: http.client.HTTPSConnection(
            host, timeout=SECONDS, context=ssl.create_default_context()
        )
    )
    headers = {
        "Authorization": signed(kept, address, contact, time.time()),
        "TTL": str(KEPT),
        "Urgency": "high" if urgent else "normal",
        "Topic": "news",
        "Content-Length": "0",
        "User-Agent": "push",
    }
    going = connect(at.netloc)
    try:
        going.request("POST", at.path + (f"?{at.query}" if at.query else ""), headers=headers)
        with going.getresponse() as answer:
            answer.read(4096)
            status = answer.status
    except (OSError, http.client.HTTPException) as error:
        raise PushError(f"the push service was not reached ({type(error).__name__})") from None
    finally:
        going.close()
    if status in (404, 410):
        raise PushError("the device ended its notifications", gone=True)
    if not 200 <= status < 300:
        raise PushError(f"the push service answered {status}")
