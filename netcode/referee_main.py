"""
Script to run a headless referee node.
"""

import argparse
import socket
import time

from game.simulation import GameState

from .net.config import ALL_WRONG, REFEREE_BIT
from .net.transport import UdpTransport
from .nodes.referee import RefereeNode

TICK = 1 / 60
PRINT_OK_EVERY = 120


def parse_addr(text):
    host, _, port = text.rpartition(":")
    try:
        return (socket.gethostbyname(host), int(port))
    except (OSError, ValueError):
        raise argparse.ArgumentTypeError("expected HOST:PORT, got %r" % text)


def parse_args():
    parser = argparse.ArgumentParser(description="Run the referee node.")
    parser.add_argument(
        "--p0",
        type=parse_addr,
        required=True,
        metavar="HOST:PORT",
        help="player 0's address",
    )
    parser.add_argument(
        "--p1",
        type=parse_addr,
        required=True,
        metavar="HOST:PORT",
        help="player 1's address",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=7002,
        help="local UDP port (default 7002)",
    )
    parser.add_argument(
        "--accept-any",
        action="store_true",
        help="accept packets from any address",
    )
    return parser.parse_args()


def describe(event):
    """Format a referee-node event for the terminal."""
    _, kind, *details = event

    if kind == "started":
        return "both players connected; match started"

    if kind == "verdict":
        frame, mask = details

        if mask == 0:
            if frame % PRINT_OK_EVERY == 0:
                return "checkpoint %d: all match" % frame
            return None

        if mask == ALL_WRONG:
            return (
                "checkpoint %d: no agreement; rolling back to last good checkpoint"
                % frame
            )

        wrong_nodes = [
            name
            for name, bit in (
                ("player 0", 1),
                ("player 1", 2),
                ("referee", REFEREE_BIT),
            )
            if mask & bit
        ]
        return "checkpoint %d: %s wrong; repairing" % (
            frame,
            ", ".join(wrong_nodes),
        )

    if kind == "repaired":
        frame, repair_kind = details
        return "repair complete (%s, frame %d)" % (repair_kind, frame)

    if kind == "silent":
        return "player(s) %s silent" % ", ".join(map(str, details[0]))

    if kind == "stopped":
        return "player(s) %s timed out; match stopped" % ", ".join(
            map(str, details[0])
        )

    return None


def main():
    args = parse_args()
    players = {0: args.p0, 1: args.p1}

    transport = UdpTransport(
        ("0.0.0.0", args.port),
        peers=None if args.accept_any else [args.p0, args.p1],
    )

    print(
        "referee listening on UDP %d, p0 %s:%d, p1 %s:%d"
        % (args.port, *args.p0, *args.p1)
    )

    try:
        # The node handles waiting for players and sending Start.
        referee = RefereeNode(transport, players, GameState())
        shown_events = 0
        next_tick = time.time()

        while not referee.stopped:
            referee.tick()

            for event in referee.events[shown_events:]:
                message = describe(event)
                if message:
                    print("frame %d: %s" % (referee.state.frame, message))
            shown_events = len(referee.events)

            next_tick += TICK
            sleep_time = next_tick - time.time()

            if sleep_time > 0:
                time.sleep(sleep_time)
            else:
                # Do not try to catch up with a long burst of rapid ticks.
                next_tick = time.time()

    except KeyboardInterrupt:
        pass
    finally:
        transport.close()


if __name__ == "__main__":
    main()
