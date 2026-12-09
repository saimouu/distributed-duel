"""
Script to run a headless referee node.

The referee needs no player addresses; it waits for the players to join:
    python -m netcode.referee_main --port 7002
"""

import argparse
import time

from game.simulation import GameState

from .net.config import ALL_WRONG, REFEREE_BIT
from .net.transport import UdpTransport
from .nodes.referee import RefereeNode

TICK = 1 / 60
PRINT_OK_EVERY = 120


def parse_args():
    parser = argparse.ArgumentParser(description="Run the referee node.")
    parser.add_argument(
        "--port",
        type=int,
        default=7002,
        help="local UDP port (default 7002)",
    )
    return parser.parse_args()


def describe(event):
    """Format a referee-node event for the terminal."""
    _, kind, *details = event

    if kind == "joined":
        pid, addr = details
        return "player %d joined from %s:%d" % (pid, *addr)

    if kind == "left":
        return "player %d left before the match started" % details[0]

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
        return "player(s) %s silent; match paused, waiting for them to rejoin" % (
            ", ".join(map(str, details[0]))
        )

    if kind == "rejoined":
        pid, addr = details
        return "player %d is back from %s:%d; resyncing" % (pid, *addr)

    if kind == "resumed":
        return "player %d resynced; match resumed" % details[0]

    if kind == "stopped":
        return "player(s) %s did not come back; match stopped" % ", ".join(
            map(str, details[0])
        )

    return None


def main():
    args = parse_args()

    transport = UdpTransport(("0.0.0.0", args.port))

    print("referee listening on UDP %d, waiting for players" % args.port)

    try:
        referee = RefereeNode(transport, GameState())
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
                next_tick = time.time()

    except KeyboardInterrupt:
        pass
    finally:
        transport.close()


if __name__ == "__main__":
    main()