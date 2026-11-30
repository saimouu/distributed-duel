"""
WORK IN PROGRESS. Needs referee connection and rollback mechanism.

Run from the project root, one command per machine:

  machine A (e.g. 192.168.1.10):
      python -m netcode.player_main --pid 0 --opponent 192.168.1.20:7000
  machine B (e.g. 192.168.1.20):
      python -m netcode.player_main --pid 1 --opponent 192.168.1.10:7000

For testing can be also run on the same machine with two different ports:
      python -m netcode.player_main --pid 0 --port 7000 --opponent 127.0.0.1:7001
      python -m netcode.player_main --pid 1 --port 7001 --opponent 127.0.0.1:7000
"""

import argparse
import socket
import time

from .net.messages import Heartbeat
from .net.transport import UdpTransport
from .nodes.player import PlayerNode

PRINT_EVERY = 120  # frames between checksum lines in the terminal
STALL_WARN = 10  # consecutive stalled ticks before the HUD complains


def parse_addr(text):
    host, _, port = text.rpartition(":")
    try:
        return (socket.gethostbyname(host), int(port))
    except (OSError, ValueError):
        raise argparse.ArgumentTypeError("expected HOST:PORT, got %r" % text)


class _Prefetched:
    def __init__(self, inner, pending):
        self._inner = inner
        self._pending = pending

    def send(self, dst, msg):
        self._inner.send(dst, msg)

    def poll(self):
        msgs, self._pending = self._pending, []
        return msgs + self._inner.poll()


def wait_for_peer(transport, pid, peer, still_waiting=lambda: True, interval=0.1):
    pending, last_send = [], 0.0
    while still_waiting():
        now = time.time()
        if now - last_send >= interval:
            transport.send(peer, Heartbeat(pid, 0))
            last_send = now
        for msg in transport.poll():
            pending.append(msg)
            if getattr(msg, "sender", None) == 1 - pid:
                return pending
        time.sleep(0.01)
    return None


def parse_args():
    p = argparse.ArgumentParser(description="Run one player node.")
    p.add_argument(
        "--pid",
        type=int,
        choices=(0, 1),
        required=True,
        help="which fighter this node controls (0 = left, 1 = right)",
    )
    p.add_argument(
        "--opponent",
        type=parse_addr,
        required=True,
        metavar="HOST:PORT",
        help="the other player's address",
    )
    p.add_argument(
        "--port",
        type=int,
        default=None,
        help="local UDP port to listen on (default 7000 + pid)",
    )
    p.add_argument(
        "--arrows",
        action="store_true",
        help="use arrow keys (L/K/Down) instead of A/D/W/F/G/S",
    )
    p.add_argument(
        "--accept-any",
        action="store_true",
        help="do not drop packets from addresses other than --opponent",
    )
    args = p.parse_args()
    if args.port is None:
        args.port = 7000 + args.pid
    return args


def main():
    args = parse_args()

    import pygame

    from game.render import P1_KEYS, P2_KEYS, H, W, draw, read_keys
    from game.simulation import GameState

    opponent = args.opponent
    transport = UdpTransport(
        ("0.0.0.0", args.port), peers=None if args.accept_any else [opponent]
    )
    name = "p%d" % args.pid
    print("%s listening on UDP %d, opponent %s:%d" % (name, args.port, *opponent))

    pygame.init()
    screen = pygame.display.set_mode((W, H))
    pygame.display.set_caption("netcode - %s" % name)
    font = pygame.font.SysFont("monospace", 14)
    clock = pygame.time.Clock()
    keymap = P2_KEYS if args.arrows else P1_KEYS

    def quit_requested():
        for e in pygame.event.get():
            if e.type == pygame.QUIT or (
                e.type == pygame.KEYDOWN and e.key == pygame.K_ESCAPE
            ):
                return True
        return False

    idle_state = GameState()

    def still_waiting():
        if quit_requested():
            return False
        draw(
            screen,
            font,
            idle_state,
            ["%s | waiting for opponent %s:%d ..." % (name, *opponent)],
        )
        pygame.display.flip()
        return True

    pending = wait_for_peer(transport, args.pid, opponent, still_waiting)
    if pending is None:
        transport.close()
        pygame.quit()
        return
    print("opponent reachable, starting")

    node = PlayerNode(args.pid, _Prefetched(transport, pending), opponent, GameState())
    stalled = 0
    running = True
    while running:
        if quit_requested():
            running = False
            continue

        before = node.state.frame
        node.tick(read_keys(pygame.key.get_pressed(), keymap))
        advanced = node.state.frame != before
        stalled = 0 if advanced else stalled + 1
        if advanced and node.state.frame % PRINT_EVERY == 0:
            print("frame %d checksum %08x" % (node.state.frame, node.state.checksum()))

        status = (
            "OK"
            if stalled < STALL_WARN
            else "STALLED %d ticks (waiting for opponent)" % stalled
        )
        draw(
            screen,
            font,
            node.state,
            [
                "%s | frame %d" % (name, node.state.frame),
                "checksum %08x" % node.state.checksum(),
                status,
            ],
        )
        pygame.display.flip()
        clock.tick(60)

    transport.close()
    pygame.quit()


if __name__ == "__main__":
    main()
