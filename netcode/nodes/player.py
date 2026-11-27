"""
Player node, no prediction, rollback or checksums here yet yet.

The node knows nothing about pygame or sockets.
"""
from ..net.messages import Input

INPUT_DELAY = 3
REDUNDANCY = 8


class PlayerNode:
    def __init__(self, pid, transport, opponent, state):
        self.pid = pid                  # 0 or 1
        self.transport = transport
        self.opponent = opponent        # opponent's address
        #self.referee = referee          # referee's address (add to init params)
        self.state = state              # Own copy of the game state

        self.local = {}                 # frame -> my input bits
        self.remote = {}                # frame -> opponent's input bits

        for f in range(INPUT_DELAY):
            self.local[f] = 0
            self.remote[f] = 0

        # add checksums later

    def tick(self, local_input):
        self._sample(local_input)
        self._send()
        self._receive()
        self._advance()

    # 1. takes current tick's input and schedules it according to INPUT_DELAY
    def _sample(self, local_input):
        f = self.state.frame + INPUT_DELAY
        if f not in self.local:
            self.local[f] = local_input

    # 2. sends latest inputs to the opponent (referee to be implemented)
    def _send(self):
        last = max(self.local)
        start = max(0, last - REDUNDANCY + 1)
        msg = Input(self.pid, start, tuple(self.local[f] for f in range(start, last + 1)))
        self.transport.send(self.opponent, msg)
        #self.transport.send(self.referee, msg)

    # 3. stores what the opponent sent
    def _receive(self):
        for msg in self.transport.poll():
            if isinstance(msg, Input) and msg.sender != self.pid:
                for i, bits in enumerate(msg.bits):
                    f = msg.start + i
                    if f >= self.state.frame:
                        self.remote.setdefault(f, bits)

    # 4. step one frame if both players inputs are known, otherwise it waits
    def _advance(self):
        f = self.state.frame
        if f not in self.local or f not in self.remote:
            return
        mine, theirs = self.local[f], self.remote[f]
        self.state.step((mine, theirs) if self.pid == 0 else (theirs, mine))

        # drop old history
        self.local.pop(f - REDUNDANCY, None)
        self.remote.pop(f, None)