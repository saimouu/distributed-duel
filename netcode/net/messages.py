"""
Messages and their wire format.

Datagram format: | Magic (1 byte) | Type (1 byte) | Body (fixed per type) |

Magic byte used to quickly filter out possible malformed or stray traffic, though in this use case it's unlikely.

The integers are little-endian.
"""

import socket
import struct
from dataclasses import dataclass, fields

MAGIC = 0xFB  # arbitary
MAX_DATAGRAM = 1200  # should be safe payload size
N_FIGHTERS = 2


class WireError(ValueError):
    """A packet could not be decoded."""


@dataclass(frozen=True)
class Join:
    """Player -> referee. Sent until the match starts."""


# Same idea as MATCH_ASSIGN in the design plan, just done by the referee
@dataclass(frozen=True)
class Peer:
    pid: int
    host: str  # IPv4 address
    port: int


@dataclass(frozen=True)
class Input:
    """
    Player -> opponent / referee
    `bits[i]` is the input of player `sender` for frame `start + i`.
    """

    sender: int
    start: int
    bits: tuple


@dataclass(frozen=True)
class Heartbeat:
    sender: int
    frame: int


@dataclass(frozen=True)
class Checksum:
    sender: int
    frame: int
    value: int


@dataclass(frozen=True)
class Verdict:
    frame: int
    wrong_mask: int


@dataclass(frozen=True)
class StateRequest:
    frame: int


@dataclass(frozen=True)
class StateSnapshot:
    frame: int
    state: tuple


@dataclass(frozen=True)
class StateAck:
    sender: int
    frame: int


@dataclass(frozen=True)
class SpectatorJoin:
    """Spectator -> referee. Sent until the first SpectatorFrame arrives."""


@dataclass(frozen=True)
class SpectatorFrame:
    """Referee -> spectator. The checkpoint state (frame + snapshot) to start watching from."""

    frame: int
    state: tuple


@dataclass(frozen=True)
class SpectatorFeed:
    """
    Referee -> spectator. Confirmed inputs of both players:
    p0[i] / p1[i] belong to frame `start + i`.
    """

    start: int
    p0: tuple
    p1: tuple


@dataclass(frozen=True)
class Start:
    """Start the game."""


@dataclass(frozen=True)
class Stop:
    reason: int


_BY_CLASS = {}
_BY_CODE = {}


def _register(cls, code, enc, dec):
    _BY_CLASS[cls] = (code, enc)
    _BY_CODE[code] = dec


def _fixed(cls, code, fmt):
    st = struct.Struct(fmt)
    names = [f.name for f in fields(cls)]
    _register(
        cls,
        code,
        lambda m: st.pack(*(getattr(m, n) for n in names)),
        lambda b: cls(*st.unpack(b)),
    )


# _fixed() called for messages with a known length.
# See the message definitions above for the ordering and types.
# Little-endian so `<` is used. The endianess shouldn't matter
#  as long as all nodes use the same one.
_fixed(Heartbeat, 2, "<BI")
_fixed(Checksum, 3, "<BII")
_fixed(Verdict, 4, "<IB")
_fixed(StateRequest, 5, "<I")
_fixed(StateAck, 7, "<BI")
_fixed(Start, 8, "<")
_fixed(Stop, 9, "<B")
_fixed(Join, 10, "<")
_fixed(SpectatorJoin, 12, "<")


_PEER = struct.Struct("<B4sH")


def _enc_peer(m):
    try:
        packed_host = socket.inet_aton(m.host)
    except OSError as e:
        raise ValueError("bad IPv4 address %r: %s" % (m.host, e)) from None
    return _PEER.pack(m.pid, packed_host, m.port)


def _dec_peer(b):
    pid, packed_host, port = _PEER.unpack(b)
    return Peer(pid, socket.inet_ntoa(packed_host), port)


_register(Peer, 11, _enc_peer, _dec_peer)


def _enc_input(m):
    return struct.pack("<BIB", m.sender, m.start, len(m.bits)) + bytes(m.bits)


def _dec_input(b):
    sender, start, n = struct.unpack_from("<BIB", b)
    if len(b) != 6 + n:
        raise WireError("input length mismatch")
    return Input(sender, start, tuple(b[6:]))


_register(Input, 1, _enc_input, _dec_input)


def _enc_snapshot(m):
    frame, rng, over, fighters = m.state
    flat = [frame, rng, over] + [v for f in fighters for v in f]
    return struct.pack("<IH%di" % len(flat), m.frame, len(flat), *flat)


def _dec_snapshot(b):
    frame, n = struct.unpack_from("<IH", b)
    if n < 3 or (n - 3) % N_FIGHTERS:
        raise WireError("bad snapshot length")
    flat = struct.unpack("<%di" % n, b[6:])
    per = (n - 3) // N_FIGHTERS
    fighters = tuple(
        tuple(flat[3 + k * per : 3 + (k + 1) * per]) for k in range(N_FIGHTERS)
    )
    return StateSnapshot(frame, (flat[0], flat[1], flat[2], fighters))


_register(StateSnapshot, 6, _enc_snapshot, _dec_snapshot)


def _dec_spectator_frame(b):
    snap = _dec_snapshot(b)  # same wire format as StateSnapshot
    return SpectatorFrame(snap.frame, snap.state)


_register(SpectatorFrame, 13, _enc_snapshot, _dec_spectator_frame)


def _enc_feed(m):
    return struct.pack("<IB", m.start, len(m.p0)) + bytes(m.p0) + bytes(m.p1)


def _dec_feed(b):
    start, n = struct.unpack_from("<IB", b)
    if len(b) != 5 + 2 * n:
        raise WireError("feed length mismatch")
    return SpectatorFeed(start, tuple(b[5 : 5 + n]), tuple(b[5 + n :]))


_register(SpectatorFeed, 14, _enc_feed, _dec_feed)


def encode(msg):
    entry = _BY_CLASS.get(type(msg))
    if entry is None:
        raise ValueError("cannot encode %r" % (msg,))
    code, enc = entry
    try:
        data = bytes((MAGIC, code)) + enc(msg)
    except struct.error as e:
        raise ValueError("cannot encode %r: %s" % (msg, e)) from None
    if len(data) > MAX_DATAGRAM:
        raise ValueError("message too large for one datagram (%d bytes)" % len(data))
    return data


def decode(data):
    if len(data) < 2 or data[0] != MAGIC:
        raise WireError("bad magic or too short")
    dec = _BY_CODE.get(data[1])
    if dec is None:
        raise WireError("unknown message type %d" % data[1])
    try:
        return dec(data[2:])
    except (struct.error, ValueError, IndexError) as e:
        raise WireError(str(e)) from None
