"""
Spectator node. The referee answers its SpectatorJoin with a SpectatorFrame
(checkpoint state), then streams SpectatorFeed messages with both players'
confirmed inputs. The spectator's Heartbeat tells the referee which frame it
needs next. A spectator never predicts or rolls back; it just replays confirmed
inputs, a little behind live play.
"""

from game.simulation import GameState

from ..net.config import HEARTBEAT_TIMEOUT, REFEREE_SENDER, SPECTATOR_SENDER
from ..net.messages import (
    Heartbeat,
    SpectatorFeed,
    SpectatorFrame,
    SpectatorJoin,
)

CATCHUP_BEHIND = 10


class SpectatorNode:
    def __init__(self, transport, referee, state=None):
        self.transport = transport
        self.referee = referee
        self.state = state if state is not None else GameState()
        self.has_state = False
        self.stopped = False

        self.inputs = {}
        self.referee_frame = 0
        self.tick_count = 0
        self.last_heard = None

    @property
    def lag(self):
        return max(0, self.referee_frame - self.state.frame)

    def tick(self):
        if self.stopped:
            return

        self.tick_count += 1
        self._receive()

        if (
            self.last_heard is not None
            and self.tick_count - self.last_heard > HEARTBEAT_TIMEOUT
        ):
            self.stopped = True
            return

        if not self.has_state:
            self.transport.send(self.referee, SpectatorJoin())
            return

        self.transport.send(self.referee, Heartbeat(SPECTATOR_SENDER, self.state.frame))
        self._advance()

    def _receive(self):
        for src, msg in self.transport.poll_from():
            if src != self.referee:
                continue
            self.last_heard = self.tick_count

            if isinstance(msg, Heartbeat):
                if msg.sender == REFEREE_SENDER:
                    self.referee_frame = msg.frame
            elif isinstance(msg, SpectatorFrame):
                if not self.has_state or msg.frame > self.state.frame:
                    self.state.restore(msg.state)
                    self.inputs = {}
                    self.has_state = True
            elif isinstance(msg, SpectatorFeed):
                for offset, pair in enumerate(zip(msg.p0, msg.p1)):
                    frame = msg.start + offset
                    if frame >= self.state.frame:
                        self.inputs.setdefault(frame, pair)

    def _advance(self):
        catching_up = self.state.frame + CATCHUP_BEHIND in self.inputs

        for _ in range(2 if catching_up else 1):
            pair = self.inputs.pop(self.state.frame, None)
            if pair is None:
                return
            self.state.step(pair)
