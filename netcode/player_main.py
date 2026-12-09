"""
Script to run a player node.

Only the referee's address is needed. The referee assigns the player ids in
join order and tells the players where each other are.

For example:
  machine R (e.g. 192.168.1.30):
      python -m netcode.referee_main
  machines A and B:
      python -m netcode.player_main --referee 192.168.1.30:7002

For testing can be also run on the same machine:
    python -m netcode.referee_main --port 7002
    python -m netcode.player_main --referee 127.0.0.1:7002   (in two terminals)

If a player is closed or loses its connection mid-match, start it again with the
same command from the same machine: the referee recognises the IP address and
puts it back into the match (the game is paused while waiting).
"""

import argparse
import socket
import time

from .net.config import STOP_OPPONENT_LEFT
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


def parse_args():
    p = argparse.ArgumentParser(description="Run one player node.")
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
    p.add_argument(
        "--arrows",
        action="store_true",
        help="use arrow keys (L/K/Down) instead of A/D/W/F/G/S",
    )
    p.add_argument(
        "--accept-any",
        action="store_true",
        help="do not drop packets from addresses other than the referee and opponent",
    )
    p.add_argument(
        "--debug-keys",
        action="store_true",
        help="F1 corrupts this node's game state (to test the referee's repair)",
    )
    return p.parse_args()


def main():
    args = parse_args()

    import pygame

    from game.render import P1_KEYS, P2_KEYS, H, W, draw, read_keys
    from game.simulation import GameState

    referee = args.referee

    transport = UdpTransport(
        ("0.0.0.0", args.port),
        peers=None if args.accept_any else [referee],
    )

    name = "player"
    print("listening on UDP %d, referee %s:%d" % (transport.addr[1], *referee))

    pygame.init()
    screen = pygame.display.set_mode((W, H))
    pygame.display.set_caption("netcode - %s" % name)
    font = pygame.font.SysFont("monospace", 14)
    clock = pygame.time.Clock()
    keymap = P2_KEYS if args.arrows else P1_KEYS

    node = PlayerNode(transport, referee, GameState())

    fault_requests = []
    last_mode = node.mode
    last_opponent = node.opponent

    def quit_requested():
        for event in pygame.event.get():
            if event.type == pygame.QUIT or (
                event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE
            ):
                return True

            if (
                args.debug_keys
                and event.type == pygame.KEYDOWN
                and event.key == pygame.K_F1
            ):
                fault_requests.append(True)

        return False

    running = True
    while running:
        if quit_requested():
            break

        if fault_requests and node.mode == "RUNNING":
            fault_requests.clear()
            node.state.fighters[0].hp -= 97
            print("frame %d: state corrupted by F1" % node.state.frame)

        previous_frame = node.state.frame
        node.tick(read_keys(pygame.key.get_pressed(), keymap))
        advanced = node.state.frame != previous_frame

        if node.opponent != last_opponent:
            name = "p%d" % node.pid
            pygame.display.set_caption("netcode - %s" % name)
            print("assigned %s, opponent at %s:%d" % (name, *node.opponent))
            last_opponent = node.opponent

        if node.mode != last_mode:
            if node.mode == "RUNNING":
                if last_mode == "WAITING":
                    print("referee started the match")
                else:
                    print("match resumed")
            elif node.mode == "PAUSED":
                print("opponent disconnected; waiting for it to rejoin")
            elif node.mode == "STOPPED":
                if node.stop_reason == STOP_OPPONENT_LEFT:
                    print("opponent did not rejoin; you win")
                else:
                    print("match stopped")
            last_mode = node.mode

        if advanced and node.state.frame % PRINT_EVERY == 0:
            print("frame %d checksum %08x" % (node.state.frame, node.state.checksum()))

        if node.mode == "WAITING":
            if node.opponent is None:
                status = "WAITING for referee / opponent to join"
            elif not node.opponent_reached:
                status = "CONNECTING to opponent"
            else:
                status = "WAITING for start"
        elif node.mode == "PAUSED":
            status = "PAUSED - waiting for opponent to rejoin"
        elif node.mode == "STOPPED":
            if node.stop_reason == STOP_OPPONENT_LEFT:
                status = "OPPONENT LEFT - you win"
            else:
                status = "STOPPED"
        else:
            stalled = 0 if advanced else getattr(node, "stalled_ticks", 0) + 1
            node.stalled_ticks = stalled
            if stalled < STALL_WARN:
                status = "OK"
            else:
                status = "STALLED %d ticks" % stalled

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