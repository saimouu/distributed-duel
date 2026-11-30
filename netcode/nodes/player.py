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
    Start,
    StateAck,
    StateRequest,
    StateSnapshot,
    Stop,
    Verdict,
)


class PlayerNode:
    def __init__(self, pid, transport, opponent, referee, state):
        self.pid = pid
        self.transport = transport
        self.opponent = opponent
        self.referee = referee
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

    def tick(self, local_input):
        if self.stopped:
            return

        self.tick_count += 1

        self.transport.send(
            self.referee,
            Heartbeat(self.pid, self.state.frame),
        )

        self._receive()

        if self.stopped:
            return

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

    # Takes current tick's input and schedules it according to INPUT_DELAY
    def _sample(self, local_input):
        frame = self.state.frame + INPUT_DELAY
        self.local.setdefault(frame, local_input)

    # Sends latest inputs to the opponent and the referee, plus unverified checksums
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
        for msg in self.transport.poll():
            if isinstance(msg, Input):
                if msg.sender == self.pid:
                    continue
                for offset, bits in enumerate(msg.bits):
                    frame = msg.start + offset
                    if frame >= self.state.frame:
                        self.remote.setdefault(frame, bits)
            elif isinstance(msg, Heartbeat):
                if msg.sender == REFEREE_SENDER:
                    self.last_referee_heartbeat = self.tick_count
            elif isinstance(msg, Start):
                if self.mode == "WAITING":
                    self.mode = "RUNNING"
                    self.last_referee_heartbeat = self.tick_count
            elif isinstance(msg, Verdict):
                # ALL_WRONG means the referee is rolling everyone back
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

        if frame not in self.local or frame not in self.remote:
            return

        my_input = self.local[frame]
        opponent_input = self.remote[frame]

        if self.pid == 0:
            inputs = (my_input, opponent_input)
        else:
            inputs = (opponent_input, my_input)

        self._step(inputs)

        self.local.pop(frame - REDUNDANCY, None)
        self.remote.pop(frame, None)
        self._prune()

    def _step(self, inputs):
        frame_being_stepped = self.state.frame
        self.applied[frame_being_stepped] = inputs

        self.state.step(inputs)

        checkpoint_frame = self.state.frame
        if checkpoint_frame % CHECKSUM_INTERVAL == 0:
            snapshot = self.state.snapshot()
            self.snaps[checkpoint_frame] = snapshot
            self.sums[checkpoint_frame] = checksum_snapshot(snapshot)

    def _resync(self, frame, snapshot):
        old_head_frame = self.state.frame
        self.state.restore(snapshot)

        for history in (self.snaps, self.sums):
            later_frames = [
                saved_frame for saved_frame in history if saved_frame >= frame
            ]
            for saved_frame in later_frames:
                del history[saved_frame]

        if frame > 0 and frame % CHECKSUM_INTERVAL == 0:
            self.snaps[frame] = snapshot
            self.sums[frame] = checksum_snapshot(snapshot)

        while self.state.frame < old_head_frame:
            inputs = self.applied.get(self.state.frame)
            if inputs is None:
                break
            self._step(inputs)

        self._prune()

    def _prune(self):
        oldest_frame_to_keep = max(
            self.verified,
            self.state.frame - HISTORY,
        )
        for history in (self.applied, self.snaps, self.sums):
            old_frames = [frame for frame in history if frame < oldest_frame_to_keep]
            for frame in old_frames:
                del history[frame]
