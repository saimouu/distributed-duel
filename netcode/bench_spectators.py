"""
Benchmark: how much does each spectator cost the referee?

Runs a referee, two players (random inputs) and N spectators in one process,
over real UDP sockets on 127.0.0.1. Only referee.tick() is timed, and the
referee's outgoing packets and bytes are counted. No windows are opened.

    python -m netcode.bench_spectators
    python -m netcode.bench_spectators --counts 0 10 50 100 --ticks 600

    python -m netcode.bench_spectators --counts 200 400 800 --big-buffer
    python -m netcode.bench_spectators --compare --plot

--plot saves the results as a CSV and a PNG with graphs (needs pandas and
matplotlib). --compare runs every count twice, with the default buffer and
with --big-buffer, and draws both in the same graphs.

Note: players and spectators share the CPU with the referee here, so the
numbers are a slightly pessimistic upper bound for a referee on its own machine.

--big-buffer gives the referee's socket a larger kernel receive buffer and lets
it read more packets per tick. Without it, the default buffer (~200 KB on
Linux) overflows at roughly 250 spectators and the rest can never join.
The kernel caps the buffer at net.core.rmem_max; the size actually granted is
printed. To allow more: sudo sysctl -w net.core.rmem_max=4194304
"""

import argparse
import random
import socket
import statistics
import time

from game.simulation import GameState

from .net import messages
from .net.transport import UdpTransport
from .nodes import referee as referee_module
from .nodes.player import PlayerNode
from .nodes.referee import RefereeNode
from .nodes.spectator import SpectatorNode

TICK_BUDGET_MS = 1000 / 60
WARMUP_LIMIT = 600  # ticks to wait for the match to start and spectators to join
KEEPING_UP_LAG = 60  # a spectator within this many frames of the referee is fine
BIG_RCVBUF = 4 * 1024 * 1024
BIG_POLL = 5000
INPUTS = [0, 0, 1, 2, 4, 8, 16, 32]


class CountingTransport(UdpTransport):
    """UdpTransport that tallies what it sends."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.packets = 0
        self.bytes = 0

    def send(self, dst, msg):
        data = messages.encode(msg)
        self.packets += 1
        self.bytes += len(data)
        try:
            self.sock.sendto(data, dst)
        except OSError:
            pass


def run(n_spectators, ticks, big_buffer=False, seed=0):
    referee_module.MAX_SPECTATORS = max(n_spectators, 1)
    rng = random.Random(seed)

    ref_transport = CountingTransport(("127.0.0.1", 0))
    if big_buffer:
        ref_transport.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, BIG_RCVBUF)
        ref_transport.MAX_PER_POLL = BIG_POLL
    rcvbuf = ref_transport.sock.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)
    ref = RefereeNode(ref_transport, GameState())
    ref_addr = ref_transport.addr

    transports = [ref_transport]

    def udp(peers=None):
        t = UdpTransport(("127.0.0.1", 0), peers=peers)
        transports.append(t)
        return t

    players = [PlayerNode(udp([ref_addr]), ref_addr, GameState()) for _ in range(2)]
    spectators = [SpectatorNode(udp([ref_addr]), ref_addr) for _ in range(n_spectators)]

    def step():
        start = time.perf_counter()
        ref.tick()
        elapsed = time.perf_counter() - start
        for p in players:
            p.tick(rng.choice(INPUTS))
        for s in spectators:
            s.tick()
        return elapsed

    try:
        for _ in range(WARMUP_LIMIT):
            step()
            if ref.mode == "RUNNING" and all(s.has_state for s in spectators):
                break
        if ref.mode != "RUNNING":
            raise RuntimeError("the match did not start (N=%d)" % n_spectators)
        for _ in range(60):
            step()

        ref_transport.packets = ref_transport.bytes = 0
        start_frame = ref.state.frame
        spectator_start = [s.state.frame for s in spectators]
        wall_start = time.perf_counter()
        samples = [step() * 1000 for _ in range(ticks)]
        wall = time.perf_counter() - wall_start

        seconds = ticks / 60
        keeping_up = sum(
            1
            for s, first in zip(spectators, spectator_start)
            if s.has_state
            and not s.stopped
            and s.state.frame - first >= ticks // 2
            and s.lag <= KEEPING_UP_LAG
        )
        samples.sort()
        return {
            "n": n_spectators,
            "avg": statistics.mean(samples),
            "p95": samples[int(0.95 * (len(samples) - 1))],
            "max": samples[-1],
            "pps": ref_transport.packets / seconds,
            "kbps": ref_transport.bytes / seconds / 1024,
            "keeping_up": keeping_up,
            "frames": ref.state.frame - start_frame,
            "wall": wall,
            "rcvbuf": rcvbuf,
        }
    finally:
        for t in transports:
            t.close()


def print_row(r):
    print(
        "%10d  %6.3f  %6.3f  %6.2f  %7.1f%%  %9.0f  %6.1f  %10s  %10d"
        % (
            r["n"],
            r["avg"],
            r["p95"],
            r["max"],
            100 * r["avg"] / TICK_BUDGET_MS,
            r["pps"],
            r["kbps"],
            "%d/%d" % (r["keeping_up"], r["n"]),
            r["frames"],
        )
    )


def plot(results, out):
    """Save the results as <out>.csv and graphs as <out>.png."""
    import matplotlib

    matplotlib.use("Agg")  # no window needed
    import matplotlib.pyplot as plt
    import pandas as pd

    df = pd.DataFrame(results)
    df["budget_pct"] = 100 * df["avg"] / TICK_BUDGET_MS
    df["served_pct"] = 100 * df["keeping_up"] / df["n"].clip(lower=1)
    df.loc[df["n"] == 0, "served_pct"] = 100
    df.to_csv(out + ".csv", index=False)

    fig, axes = plt.subplots(1, 3, figsize=(16, 4.8))
    tick_ax, served_ax, bw_ax = axes

    for mode, group in df.groupby("mode", sort=False):
        group = group.sort_values("n")
        line = tick_ax.plot(group["n"], group["avg"], marker="o", label=mode + " (avg)")
        tick_ax.fill_between(
            group["n"],
            group["avg"],
            group["p95"],
            color=line[0].get_color(),
            alpha=0.2,
            label=mode + " (avg to p95)",
        )
        served_ax.plot(group["n"], group["keeping_up"], marker="o", label=mode)
        bw_ax.plot(group["n"], group["kbps"], marker="o", label=mode)

    max_n = df["n"].max()

    tick_ax.axhline(TICK_BUDGET_MS, color="red", linestyle="--", label="16.7 ms budget")
    tick_ax.set_title("Referee tick time")
    tick_ax.set_xlabel("spectators")
    tick_ax.set_ylabel("ms per tick")
    tick_ax.set_ylim(bottom=0)

    served_ax.plot([0, max_n], [0, max_n], color="grey", linestyle=":", label="all served")
    served_ax.set_title("Spectators actually served")
    served_ax.set_xlabel("spectators connecting")
    served_ax.set_ylabel("spectators keeping up")
    served_ax.set_ylim(bottom=0)

    bw_ax.set_title("Referee upload bandwidth")
    bw_ax.set_xlabel("spectators")
    bw_ax.set_ylabel("KB/s sent")
    bw_ax.set_ylim(bottom=0)

    for ax in axes:
        ax.set_xlim(left=0)
        ax.grid(True, alpha=0.3)
        ax.legend(fontsize=8)

    fig.suptitle("Spectator load on one referee (60 ticks/s, localhost UDP)")
    fig.tight_layout()
    fig.savefig(out + ".png", dpi=130)
    print("saved %s.csv and %s.png" % (out, out))


def main():
    parser = argparse.ArgumentParser(description="Spectator load benchmark.")
    parser.add_argument(
        "--counts",
        type=int,
        nargs="+",
        default=[0, 1, 10, 25, 50, 100, 200, 300, 400],
        help="spectator counts to test",
    )
    parser.add_argument(
        "--ticks", type=int, default=600, help="measured ticks per run (600 = 10 s)"
    )
    parser.add_argument(
        "--big-buffer",
        action="store_true",
        help="larger receive buffer and per-tick read limit for the referee",
    )
    parser.add_argument(
        "--compare",
        action="store_true",
        help="run every count with both the default and the big buffer",
    )
    parser.add_argument(
        "--plot", action="store_true", help="save a CSV and a PNG with graphs"
    )
    parser.add_argument(
        "--out",
        default="bench_spectators",
        help="file name (without extension) for --plot (default bench_spectators)",
    )
    args = parser.parse_args()

    if args.compare:
        modes = [False, True]
    else:
        modes = [args.big_buffer]

    header = "spectators  avg ms  p95 ms  max ms  budget %  packets/s    KB/s  keeping up  ref frames"
    results = []
    for big_buffer in modes:
        mode = "big buffer" if big_buffer else "default buffer"
        for i, n in enumerate(sorted(args.counts)):
            r = run(n, args.ticks, big_buffer)
            r["mode"] = mode
            if i == 0:
                print("\n%s: referee receive buffer %d KB" % (mode, r["rcvbuf"] // 1024))
                print(header)
            print_row(r)
            results.append(r)

    if args.plot:
        plot(results, args.out)


if __name__ == "__main__":
    main()