"""
Spectator node and its runner. It only needs the referee's address:

    python -m netcode.spectator --referee 192.168.1.30:7002

It can be started before or during a match. The referee answers its SpectatorJoin
with a SpectatorFrame (checkpoint state), then streams SpectatorFeed messages with
both players' confirmed inputs. The spectator's Heartbeat tells the referee which
frame it needs next. A spectator never predicts or
rolls back; it just replays confirmed inputs, a little behind live play.
"""

import argparse

from game.simulation import GameState

from .net.config import HEARTBEAT_TIMEOUT, REFEREE_SENDER, SPECTATOR_SENDER
from .net.messages import (
    Heartbeat,
    SpectatorFeed,
    SpectatorFrame,
    SpectatorJoin,
)
from .net.transport import UdpTransport
from .player_main import parse_addr

CATCHUP_BEHIND = 10


class SpectatorNode:
    def __init__(self, transport, referee, state=None):
        self.transport = transport
        self.referee = referee
        self.state = state if state is not None else GameState()
        self.has_state = False
        self.stopped = False

        self.inputs = {}  # frame -> (p0_bits, p1_bits), confirmed by the referee
        self.referee_frame = 0
        self.tick_count = 0
        self.last_heard = None  # tick of the latest packet from the referee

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
            self.stopped = True  # the referee went quiet (match over/crashed)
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


def parse_args():
    p = argparse.ArgumentParser(description="Run one spectator node.")
    p.add_argument(
        "--referee",
        type=parse_addr,
        required=True,
        metavar="HOST:PORT",
        help="the referee's address",
    )
    p.add_argument(
        "--port",
        type=int,
        default=0,
        help="local UDP port to listen on (default: any free port)",
    )
    return p.parse_args()


def main():
    args = parse_args()

    import pygame

    from game.render import H, W, draw

    transport = UdpTransport(("0.0.0.0", args.port), peers=[args.referee])
    print("listening on UDP %d, referee %s:%d" % (transport.addr[1], *args.referee))

    pygame.init()
    screen = pygame.display.set_mode((W, H))
    pygame.display.set_caption("netcode - spectator")
    font = pygame.font.SysFont("monospace", 14)
    clock = pygame.time.Clock()

    node = SpectatorNode(transport, args.referee)

    running = True
    while running:
        for event in pygame.event.get():
            if event.type == pygame.QUIT or (
                event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE
            ):
                running = False

        node.tick()

        if node.stopped:
            status = "STOPPED (referee went quiet)"
        elif not node.has_state:
            status = "WAITING for the referee"
        else:
            status = "WATCHING, %d frames behind" % node.lag

        draw(
            screen,
            font,
            node.state,
            [
                "spectator | frame %d" % node.state.frame,
                "checksum %08x" % node.state.checksum(),
                status,
            ],
        )
        clock.tick(60)

    transport.close()
    pygame.quit()


if __name__ == "__main__":
    main()
