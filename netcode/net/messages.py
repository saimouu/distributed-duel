"""
Messages and their wire format.

Datagram format: | Magic (1 byte) | Type (1 byte) | Body (fixed per type) |

Magic byte used to quickly filter out possible malformed or stray traffic, though in this use case it's unlikely.

The integers are little-endian.
"""

import struct
from dataclasses import dataclass, fields

MAGIC = 0xFB  # arbitary
MAX_DATAGRAM = 1200  # should be safe payload size


class WireError(ValueError):
    """A packet could not be decoded."""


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
    frame: int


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
_fixed(StateAck, 7, "<I")
_fixed(Start, 8, "<")
_fixed(Stop, 9, "<B")
