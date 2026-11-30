"""
Run the referee node (no window, only a terminal). Start this first, then the two players.

Run from the project root:

  python -m netcode.referee_main --p0 192.168.1.10:7000 --p1 192.168.1.20:7000
  python -m netcode.referee_main --p0 127.0.0.1:7000 --p1 127.0.0.1:7001 --port 7002   (all on one machine)

  --p0 / --p1   the players' addresses (the same ones they listen on)
  --port        UDP port the referee listens on (default 7002); players pass it as --referee HOST:PORT

Startup: the referee waits until both players have said hello, then sends them START and
keeps repeating it until both have started sending inputs. After that it runs at 60 ticks/s:
it simulates the game from the players' inputs, votes on their checksums every
CHECKSUM_INTERVAL frames, repairs whoever is wrong and stops the match if a player stays
silent longer than the reconnect window (see net/config.py). Ctrl+C quits.
"""

import argparse
import time

from game.simulation import GameState

from .net.config import ALL_WRONG, REFEREE_BIT
from .net.messages import Input, Start
from .net.transport import UdpTransport
from .nodes.referee import RefereeNode
from .player_main import Prefetched, parse_addr

TICK = 1 / 60
PRINT_OK_EVERY = 120


def parse_args():
    p = argparse.ArgumentParser(description="Run the referee node.")
    p.add_argument("--p0", type=parse_addr, required=True, metavar="HOST:PORT",
                   help="player 0's address")
    p.add_argument("--p1", type=parse_addr, required=True, metavar="HOST:PORT",
                   help="player 1's address")
    p.add_argument("--port", type=int, default=7002,
                   help="local UDP port to listen on (default 7002)")
    p.add_argument("--accept-any", action="store_true",
                   help="do not drop packets from addresses other than --p0 and --p1")
    return p.parse_args()


def wait_for_players(transport, interval=0.01):
    """Collect messages until both players have been heard from. Returns them."""
    heard, pending = set(), []
    while len(heard) < 2:
        for msg in transport.poll():
            pending.append(msg)
            sender = getattr(msg, "sender", None)
            if sender in (0, 1):
                heard.add(sender)
        time.sleep(interval)
    return pending


def start_players(transport, addrs, pending, interval=0.1, give_up=10.0):
    """
    Send START to both players until each has started sending Input.
    Everything received meanwhile goes into `pending`, so no early input is lost.
    """
    running, last, t0 = set(), 0.0, time.time()
    while len(running) < 2 and time.time() - t0 < give_up:
        now = time.time()
        if now - last >= interval:
            for addr in addrs.values():
                transport.send(addr, Start())
            last = now
        for msg in transport.poll():
            pending.append(msg)
            if isinstance(msg, Input):
                running.add(msg.sender)
        time.sleep(0.01)
    return pending


def describe(event):
    """One terminal line for a referee event, or None if it is not worth printing."""
    _, kind, *rest = event
    if kind == "verdict":
        frame, mask = rest
        if mask == 0:
            return "checkpoint %d: all match" % frame if frame % PRINT_OK_EVERY == 0 else None
        if mask == ALL_WRONG:
            return "checkpoint %d: nobody agrees -> rolling everyone back to the last good checkpoint" % frame
        wrong = [n for n, bit in (("player 0", 1), ("player 1", 2), ("referee", REFEREE_BIT)) if mask & bit]
        return "checkpoint %d: %s wrong -> repairing" % (frame, ", ".join(wrong))
    if kind == "repaired":
        frame, how = rest
        return "repair done (%s, frame %d)" % (how, frame)
    if kind == "silent":
        return "player(s) %s silent, game paused" % ", ".join(map(str, rest[0]))
    if kind == "stopped":
        return "player(s) %s did not come back, match stopped" % ", ".join(map(str, rest[0]))
    return None


def main():
    args = parse_args()
    addrs = {0: args.p0, 1: args.p1}
    transport = UdpTransport(
        ("0.0.0.0", args.port),
        peers=None if args.accept_any else [args.p0, args.p1],
    )
    print("referee listening on UDP %d, p0 %s:%d, p1 %s:%d" % (args.port, *args.p0, *args.p1))

    try:
        print("waiting for both players ...")
        pending = wait_for_players(transport)
        print("both players reachable, sending start")
        pending = start_players(transport, addrs, pending)
        print("match running")

        ref = RefereeNode(Prefetched(transport, pending), addrs, GameState())
        shown = 0
        next_tick = time.time()
        while not ref.stopped:
            ref.tick()
            for event in ref.events[shown:]:
                line = describe(event)
                if line:
                    print("frame %d: %s" % (ref.state.frame, line))
            shown = len(ref.events)

            next_tick += TICK
            delay = next_tick - time.time()
            if delay > 0:
                time.sleep(delay)
            else:
                next_tick = time.time()
    except KeyboardInterrupt:
        pass
    finally:
        transport.close()


if __name__ == "__main__":
    main()