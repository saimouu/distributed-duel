"""
Script to run a spectator node.

Only the referee's address is needed. The spectator can be started before or
during a match and never takes part in it:

    python -m netcode.spectator_main --referee 192.168.1.30:7002

Esc quits.
"""

import argparse

from .net.transport import UdpTransport
from .nodes.spectator import SpectatorNode
from .player_main import parse_addr

PRINT_EVERY = 120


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

    referee = args.referee

    transport = UdpTransport(("0.0.0.0", args.port), peers=[referee])
    print("listening on UDP %d, referee %s:%d" % (transport.addr[1], *referee))

    pygame.init()
    screen = pygame.display.set_mode((W, H))
    pygame.display.set_caption("netcode - spectator")
    font = pygame.font.SysFont("monospace", 14)
    clock = pygame.time.Clock()

    node = SpectatorNode(transport, referee)

    last_has_state = False
    last_stopped = False

    running = True
    while running:
        for event in pygame.event.get():
            if event.type == pygame.QUIT or (
                event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE
            ):
                running = False

        previous_frame = node.state.frame
        node.tick()
        advanced = node.state.frame != previous_frame

        if node.has_state != last_has_state:
            print("watching from frame %d" % node.state.frame)
            last_has_state = node.has_state

        if node.stopped != last_stopped:
            print("referee went quiet; stopped")
            last_stopped = node.stopped

        if advanced and node.state.frame % PRINT_EVERY == 0:
            print("frame %d checksum %08x" % (node.state.frame, node.state.checksum()))

        if node.stopped:
            status = "STOPPED"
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
