from game.simulation import GameState, checksum_snapshot

from ..net.config import (
    ALL_WRONG,
    CHECKSUM_INTERVAL,
    HEARTBEAT_TIMEOUT,
    HISTORY,
    INPUT_DELAY,
    MAX_REPORTS,
    REDUNDANCY,
    REFEREE_SENDER,
)
from ..net.messages import (
    Checksum,
    Heartbeat,
    Input,
    Join,
    Peer,
    Start,
    StateAck,
    StateRequest,
    StateSnapshot,
    Stop,
    Verdict,
)


class PlayerNode:
    def __init__(self, transport, referee, state):
        self.pid = None  # assigned by the referee
        self.transport = transport
        self.referee = referee
        self.opponent = None  # address, received from the referee
        self.opponent_reached = False  # have we heard from the opponent directly?
        self.state = state if state is not None else GameState()
        self.stopped = False

        self.local = {}  # frame -> my input bits
        self.remote = {}  # frame -> opponent's input bits

        for f in range(INPUT_DELAY):
            self.local[f] = 0
            self.remote[f] = 0

        self.applied = {}  # frame -> (p0_bits, p1_bits)
        self.snaps = {}  # checkpoint frame -> snapshot
        self.sums = {}  # checkpoint frame -> checksum
        self.verified = 0  # last checkpoint the referee has given a verdict on

        self.tick_count = 0
        self.last_referee_heartbeat = 0

        self.mode = "WAITING"

        self.rollback_snaps = {}

    def tick(self, local_input):
        if self.stopped:
            return

        self.tick_count += 1

        self._receive()

        if self.stopped:
            return

        self._send_presence()

        if self.mode != "RUNNING":
            return

        if (
            self.last_referee_heartbeat is None
            or self.tick_count - self.last_referee_heartbeat > HEARTBEAT_TIMEOUT
        ):
            self.mode = "STOPPED"
            self.stopped = True
            return

        self._sample(local_input)
        self._send()
        self._advance()

    def _send_presence(self):
        if self.mode == "WAITING":
            self.transport.send(self.referee, Join())

        if self.opponent is None:
            return

        heartbeat = Heartbeat(self.pid, self.state.frame)

        if self.mode == "WAITING":
            self.transport.send(self.opponent, heartbeat)

        if self.opponent_reached:
            self.transport.send(self.referee, heartbeat)

    def _sample(self, local_input):
        frame = self.state.frame + INPUT_DELAY
        self.local.setdefault(frame, local_input)

    def _send(self):
        if not self.local:
            return

        last_frame = max(self.local)

        start_frame = last_frame
        while (
            start_frame > 0
            and last_frame - start_frame + 1 < REDUNDANCY
            and start_frame - 1 in self.local
        ):
            start_frame -= 1

        input_bits = tuple(
            self.local[frame] for frame in range(start_frame, last_frame + 1)
        )
        input_message = Input(self.pid, start_frame, input_bits)

        self.transport.send(self.opponent, input_message)
        self.transport.send(self.referee, input_message)

        unverified_frames = sorted(
            frame for frame in self.sums if frame > self.verified
        )

        for frame in unverified_frames[:MAX_REPORTS]:
            checksum_message = Checksum(
                self.pid,
                frame,
                self.sums[frame],
            )
            self.transport.send(self.referee, checksum_message)

    def _receive(self):
        for src, msg in self.transport.poll_from():
            if src == self.opponent and isinstance(msg, (Heartbeat, Input)):
                self.opponent_reached = True

            if isinstance(msg, Peer):
                address = (msg.host, msg.port)
                if (
                    src == self.referee
                    and self.mode == "WAITING"
                    and address != self.opponent
                ):
                    self.pid = msg.pid
                    self.opponent = address
                    self.opponent_reached = False
                    self.transport.add_peer(address)
            elif isinstance(msg, Input):
                if msg.sender == self.pid:
                    continue

                rollback_from = None
                oldest = max(0, self.state.frame - HISTORY)

                for offset, bits in enumerate(msg.bits):
                    frame = msg.start + offset
                    if frame < oldest:
                        continue

                    # Store the real input, replacing any prediction.
                    self.remote[frame] = bits

                    if frame < self.state.frame:
                        used = self.applied.get(frame)
                        if used is not None and used[1 - self.pid] != bits:
                            rollback_from = (
                                frame
                                if rollback_from is None
                                else min(rollback_from, frame)
                            )

                if rollback_from is not None:
                    self._rollback(rollback_from)
            elif isinstance(msg, Heartbeat):
                if msg.sender == REFEREE_SENDER:
                    self.last_referee_heartbeat = self.tick_count
            elif isinstance(msg, Start):
                if self.mode == "WAITING" and self.opponent_reached:
                    self.mode = "RUNNING"
                    self.last_referee_heartbeat = self.tick_count
            elif isinstance(msg, Verdict):
                if msg.wrong_mask != ALL_WRONG:
                    self.verified = max(self.verified, msg.frame)
                    self._prune()
            elif isinstance(msg, StateRequest):
                # The referee asks to provide our saved state at a checkpoint
                snapshot = self.snaps.get(msg.frame)
                if snapshot is not None:
                    reply = StateSnapshot(msg.frame, snapshot)
                    self.transport.send(self.referee, reply)
            elif isinstance(msg, StateSnapshot):
                # Install referee provided state unless it's outdated
                if msg.frame >= self.verified:
                    self._resync(msg.frame, msg.state)
                # Ack so the referee can finish repair
                ack = StateAck(self.pid, msg.frame)
                self.transport.send(self.referee, ack)
            elif isinstance(msg, Stop):
                self.mode = "STOPPED"
                self.stopped = True

    def _advance(self):
        frame = self.state.frame
        if frame not in self.local:
            return

        opponent_input = self.remote.get(frame)
        if opponent_input is None:
            opponent_input = self._predict_remote(frame)

        my_input = self.local[frame]
        inputs = (
            (my_input, opponent_input) if self.pid == 0 else (opponent_input, my_input)
        )
        self._step(inputs)

    def _step(self, inputs):
        frame = self.state.frame

        self.rollback_snaps[frame] = self.state.snapshot()
        self.applied[frame] = inputs
        self.state.step(inputs)

        checkpoint_frame = self.state.frame
        if checkpoint_frame % CHECKSUM_INTERVAL == 0:
            snapshot = self.state.snapshot()
            self.snaps[checkpoint_frame] = snapshot
            self.sums[checkpoint_frame] = checksum_snapshot(snapshot)

    def _resync(self, frame, snapshot):
        old_head_frame = self.state.frame
        self.state.restore(snapshot)

        for history in (
            self.applied,
            self.rollback_snaps,
            self.snaps,
            self.sums,
        ):
            for saved_frame in list(history):
                if saved_frame >= frame:
                    del history[saved_frame]

        if frame > 0 and frame % CHECKSUM_INTERVAL == 0:
            self.snaps[frame] = snapshot
            self.sums[frame] = checksum_snapshot(snapshot)

        while self.state.frame < old_head_frame:
            if self.state.frame not in self.local:
                break
            self._advance()

        self._prune()

    def _predict_remote(self, frame):
        # Continue the opponent's most recent input
        previous = self.applied.get(frame - 1)
        if previous is not None:
            return previous[1 - self.pid]

        # fallback
        earlier = [f for f in self.remote if f < frame]
        if earlier:
            return self.remote[max(earlier)]
        return 0

    def _rollback(self, frame):
        snapshot = self.rollback_snaps.get(frame)
        if snapshot is None:
            return

        old_head = self.state.frame
        self.state.restore(snapshot)

        # Invalidate results from the corrected frame onward
        for history in (
            self.applied,
            self.rollback_snaps,
            self.snaps,
            self.sums,
        ):
            for saved_frame in list(history):
                if saved_frame >= frame:
                    del history[saved_frame]

        # Replay using real inputs
        while self.state.frame < old_head:
            current = self.state.frame
            if current not in self.local:
                break
            self._advance()

    def _prune(self):
        oldest_frame_to_keep = max(
            self.verified,
            self.state.frame - HISTORY,
        )

        for history in (
            self.local,
            self.remote,
            self.applied,
            self.rollback_snaps,
            self.snaps,
            self.sums,
        ):
            for frame in list(history):
                if frame < oldest_frame_to_keep:
                    del history[frame]
