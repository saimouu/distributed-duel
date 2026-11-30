"""
Player node. No prediction or rollback yet, but it takes part in checksum votes
and applies state corrections from the referee.
 
The node knows nothing about pygame or sockets.
 
Checkpoint frame F means "state.frame == F", i.e. the state right after frame F-1 was stepped.
Referee and players must use exactly this definition.
"""
from ..net.config import (
    ALL_WRONG, CHECKSUM_INTERVAL, HISTORY, INPUT_DELAY, MAX_REPORTS, REDUNDANCY,
)
from ..net.messages import (
    Checksum, Input, StateAck, StateRequest, StateSnapshot, Stop, Verdict,
)
from game.simulation import checksum_snapshot
 
 
class PlayerNode:
    def __init__(self, pid, transport, opponent, referee, state):
        self.pid = pid                  # 0 or 1
        self.transport = transport
        self.opponent = opponent        # opponent's address
        self.referee = referee          # referee's address
        self.state = state              # Own copy of the game state
        self.stopped = False
 
        self.local = {}                 # frame -> my input bits
        self.remote = {}                # frame -> opponent's input bits
 
        for f in range(INPUT_DELAY):
            self.local[f] = 0
            self.remote[f] = 0
 
        # History needed to repair this node. Kept from `verified` onwards.
        self.applied = {}               # frame -> (p0_bits, p1_bits) that were fed to step()
        self.snaps = {}                 # checkpoint frame -> snapshot
        self.sums = {}                  # checkpoint frame -> checksum
        self.verified = 0               # last checkpoint the referee has given a verdict on
 
    def tick(self, local_input):
        if self.stopped:
            return
        self._sample(local_input)
        self._send()
        self._receive()
        self._advance()
 
    # 1. takes current tick's input and schedules it according to INPUT_DELAY
    def _sample(self, local_input):
        f = self.state.frame + INPUT_DELAY
        if f not in self.local:
            self.local[f] = local_input
 
    # 2. sends latest inputs to the opponent and the referee, plus unverified checksums
    def _send(self):
        last = max(self.local)
        start = max(0, last - REDUNDANCY + 1)
        msg = Input(self.pid, start, tuple(self.local[f] for f in range(start, last + 1)))
        self.transport.send(self.opponent, msg)
        self.transport.send(self.referee, msg)
 
        todo = sorted(f for f in self.sums if f > self.verified)[:MAX_REPORTS]
        for f in todo:
            self.transport.send(self.referee, Checksum(self.pid, f, self.sums[f]))
 
    # 3. stores what the opponent sent and handles messages from the referee
    def _receive(self):
        for msg in self.transport.poll():
            if isinstance(msg, Input):
                if msg.sender != self.pid:
                    for i, bits in enumerate(msg.bits):
                        f = msg.start + i
                        if f >= self.state.frame:
                            self.remote.setdefault(f, bits)
            elif isinstance(msg, Verdict):
                if msg.wrong_mask != ALL_WRONG:
                    self.verified = max(self.verified, msg.frame)
                    self._prune()
            elif isinstance(msg, StateRequest):
                snap = self.snaps.get(msg.frame)
                if snap is not None:
                    self.transport.send(self.referee, StateSnapshot(msg.frame, snap))
            elif isinstance(msg, StateSnapshot):
                if msg.frame >= self.verified:
                    self._resync(msg.frame, msg.state)
                self.transport.send(self.referee, StateAck(self.pid, msg.frame))
            elif isinstance(msg, Stop):
                self.stopped = True
 
    # 4. step one frame if both players inputs are known, otherwise it waits
    def _advance(self):
        f = self.state.frame
        if f not in self.local or f not in self.remote:
            return
        mine, theirs = self.local[f], self.remote[f]
        self._step((mine, theirs) if self.pid == 0 else (theirs, mine))
 
        # drop old history
        self.local.pop(f - REDUNDANCY, None)
        self.remote.pop(f, None)
        self._prune()
 
    def _step(self, inputs):
        self.applied[self.state.frame] = inputs
        self.state.step(inputs)
        g = self.state.frame
        if g % CHECKSUM_INTERVAL == 0:
            snap = self.state.snapshot()
            self.snaps[g] = snap
            self.sums[g] = checksum_snapshot(snap)
 
    def _resync(self, frame, snap):
        """Replace our state with the referee's snapshot of `frame`, then replay to where we were."""
        target = self.state.frame
        self.state.restore(snap)
        for d in (self.snaps, self.sums):
            for g in [g for g in d if g >= frame]:
                del d[g]
        if frame % CHECKSUM_INTERVAL == 0 and frame > 0:
            self.snaps[frame] = snap
            self.sums[frame] = checksum_snapshot(snap)
        while self.state.frame < target:
            inputs = self.applied.get(self.state.frame)
            if inputs is None:
                break
            self._step(inputs)
        self._prune()
 
    def _prune(self):
        floor = max(self.verified, self.state.frame - HISTORY)
        for d in (self.applied, self.snaps, self.sums):
            for f in [f for f in d if f < floor]:
                del d[f]
 