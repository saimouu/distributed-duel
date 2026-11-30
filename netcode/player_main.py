"""
WORK IN PROGRESS. Needs rollback mechanism (prediction).

Run from the project root, one command per machine. The referee has to be running
first (see referee_main.py); players wait for its START before the game begins.

  machine R (e.g. 192.168.1.30):
      python -m netcode.referee_main --p0 192.168.1.10:7000 --p1 192.168.1.20:7000
  machine A (e.g. 192.168.1.10):
      python -m netcode.player_main --pid 0 --opponent 192.168.1.20:7000 --referee 192.168.1.30:7002
  machine B (e.g. 192.168.1.20):
      python -m netcode.player_main --pid 1 --opponent 192.168.1.10:7000 --referee 192.168.1.30:7002

For testing can be also run on the same machine with different ports (three terminals):
      python -m netcode.referee_main --p0 127.0.0.1:7000 --p1 127.0.0.1:7001 --port 7002
      python -m netcode.player_main --pid 0 --port 7000 --opponent 127.0.0.1:7001 --referee 127.0.0.1:7002
      python -m netcode.player_main --pid 1 --port 7001 --opponent 127.0.0.1:7000 --referee 127.0.0.1:7002

With --debug-keys, F1 silently corrupts this node's game state, so you can watch the referee's
checksum vote catch it and repair the node (see the referee's terminal).
"""

import argparse
import socket
import time

from .net.messages import Heartbeat, Start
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


class Prefetched:
    def __init__(self, inner, pending):
        self._inner = inner
        self._pending = pending

    def send(self, dst, msg):
        self._inner.send(dst, msg)

    def poll(self):
        msgs, self._pending = self._pending, []
        return msgs + self._inner.poll()


def wait_for_start(transport, pid, referee, still_waiting=lambda: True, interval=0.1):
    pending, last_send = [], 0.0
    while still_waiting():
        now = time.time()
        if now - last_send >= interval:
            transport.send(referee, Heartbeat(pid, 0))
            last_send = now
        msgs = transport.poll()
        pending += [m for m in msgs if not isinstance(m, Start)]
        if any(isinstance(m, Start) for m in msgs):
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
        "--referee",
        type=parse_addr,
        required=True,
        metavar="HOST:PORT",
        help="the referee's address",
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
        help="do not drop packets from addresses other than --opponent and --referee",
    )
    p.add_argument(
        "--debug-keys",
        action="store_true",
        help="F1 corrupts this node's game state (to test the referee's repair)",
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
    referee = args.referee
    transport = UdpTransport(
        ("0.0.0.0", args.port),
        peers=None if args.accept_any else [opponent, referee],
    )
    name = "p%d" % args.pid
    print(
        "%s listening on UDP %d, opponent %s:%d, referee %s:%d"
        % (name, args.port, *opponent, *referee)
    )

    pygame.init()
    screen = pygame.display.set_mode((W, H))
    pygame.display.set_caption("netcode - %s" % name)
    font = pygame.font.SysFont("monospace", 14)
    clock = pygame.time.Clock()
    keymap = P2_KEYS if args.arrows else P1_KEYS

    fault_requests = []

    def quit_requested():
        for e in pygame.event.get():
            if e.type == pygame.QUIT or (
                e.type == pygame.KEYDOWN and e.key == pygame.K_ESCAPE
            ):
                return True
            if args.debug_keys and e.type == pygame.KEYDOWN and e.key == pygame.K_F1:
                fault_requests.append(1)
        return False

    idle_state = GameState()

    def still_waiting():
        if quit_requested():
            return False
        draw(
            screen,
            font,
            idle_state,
            ["%s | waiting for referee %s:%d ..." % (name, *referee)],
        )
        pygame.display.flip()
        return True

    pending = wait_for_start(transport, args.pid, referee, still_waiting)
    if pending is None:
        transport.close()
        pygame.quit()
        return
    print("referee says start")
    fault_requests.clear()

    node = PlayerNode(
        args.pid, Prefetched(transport, pending), opponent, referee, GameState()
    )
    stalled = 0
    stop_reported = False
    running = True
    while running:
        if quit_requested():
            running = False
            continue
        if fault_requests:
            fault_requests.clear()
            node.state.fighters[0].hp -= 97
            print("frame %d: state corrupted by F1" % node.state.frame)

        before = node.state.frame
        node.tick(read_keys(pygame.key.get_pressed(), keymap))
        advanced = node.state.frame != before
        stalled = 0 if advanced else stalled + 1
        if advanced and node.state.frame % PRINT_EVERY == 0:
            print("frame %d checksum %08x" % (node.state.frame, node.state.checksum()))
        if node.stopped and not stop_reported:
            print("the referee stopped the match")
            stop_reported = True

        if node.stopped:
            status = "STOPPED by referee"
        elif stalled < STALL_WARN:
            status = "OK"
        else:
            status = "STALLED %d ticks (waiting for opponent)" % stalled
        draw(
            screen,
            font,
            node.state,
            [
                "%s | frame %d" % (name, node.state.frame),
                "checksum %08x" % node.state.checksum(),
                status,
                "verified checkpoint %d" % node.verified,
            ],
        )
        pygame.display.flip()
        clock.tick(60)

    transport.close()
    pygame.quit()


if __name__ == "__main__":
    main()