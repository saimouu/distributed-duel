from game.simulation import GameState, checksum_snapshot

from ..net.config import (
    ALL_WRONG,
    CHECKSUM_INTERVAL,
    HEARTBEAT_TIMEOUT,
    HISTORY,
    INPUT_DELAY,
    MAX_SPECTATORS,
    PLAYERS,
    RECONNECT_WINDOW,
    REFEREE_SENDER,
    RESEND_AFTER,
    SPECTATOR_BATCH,
    SPECTATOR_HISTORY,
    SPECTATOR_SENDER,
    STOP_OPPONENT_LEFT,
    STOP_PAUSE,
)
from ..net.messages import (
    Checksum,
    Heartbeat,
    Input,
    Join,
    Peer,
    SpectatorFeed,
    SpectatorFrame,
    SpectatorJoin,
    Start,
    StateAck,
    StateRequest,
    StateSnapshot,
    Stop,
    Verdict,
)


class RefereeNode:
    def __init__(self, transport, state=None):
        self.transport = transport
        self.players = {}  # pid -> address, filled in as players join
        self.last_heard = {}  # pid -> tick of the latest packet, used while waiting
        self.state = state if state is not None else GameState()

        self.inputs = {p: {f: 0 for f in range(INPUT_DELAY)} for p in PLAYERS}

        self.cur_tick = 0
        self.own = {}  # referee's own checksums (frame: (checksum, snapshot))
        self.pending = {}  # players' checksums (frame: (pid: checksum))
        self.last_good = (
            self.state.frame,
            self.state.snapshot(),
        )  # last checkpoint a majority agreed on
        self.verdicts = {}
        self.repair = None  # repair in progress

        self.last_seen = {p: 0 for p in PLAYERS}
        self.silent_since = None  # tick when a player went silent (match paused)
        self.rejoin = None  # a returning player being brought back up to date
        self.stopped = False
        self.events = []

        self.mode = "WAITING"
        self.started_players = set()

        # addr -> {"heard": tick, "next": next frame it needs, "need_snap": bool, "snap": tick or None}
        self.spectators = {}

    @property
    def paused(self):
        return self.silent_since is not None

    def tick(self):
        if self.stopped:
            return

        self.cur_tick += 1
        self._receive()

        if self.mode == "WAITING":
            self._drop_missing()
            self._send_heartbeats()
            if all(self.last_seen[pid] > 0 for pid in PLAYERS):
                self.mode = "RUNNING"
                self.events.append((self.cur_tick, "started"))
            else:
                return

        self._watchdog()

        if self.stopped:
            return

        for pid in PLAYERS:
            if pid not in self.started_players:
                self._send(pid, Start())

        self._advance()
        self._vote()
        self._service_repair()
        self._service_rejoin()
        self._send_heartbeats()
        self._send_spectators()

    def _receive(self):
        for src, msg in self.transport.poll_from():
            if isinstance(msg, SpectatorJoin):
                self._handle_spectator_join(src)
                continue
            if src in self.spectators:
                if isinstance(msg, Heartbeat) and msg.sender == SPECTATOR_SENDER:
                    self._handle_spectator_heartbeat(src, msg)
                continue

            if isinstance(msg, Join):
                self._handle_join(src)
                continue

            pid = self._pid_of(src)
            if pid is None or getattr(msg, "sender", pid) != pid:
                continue
            self.last_heard[pid] = self.cur_tick

            if isinstance(msg, Input):
                self._handle_input(msg)
            elif isinstance(msg, Checksum):
                self._handle_checksum(msg)
            elif isinstance(msg, Heartbeat):
                self._mark_seen(msg.sender)
            elif isinstance(msg, StateSnapshot):
                self._handle_state_snapshot(msg)
            elif isinstance(msg, StateAck):
                self._handle_ack(msg)

    def _handle_spectator_join(self, src):
        if self._pid_of(src) is not None:
            return

        spec = self.spectators.get(src)
        if spec is None:
            if len(self.spectators) >= MAX_SPECTATORS:
                return
            spec = self.spectators[src] = {"next": 0, "snap": None}
            self.events.append((self.cur_tick, "spectator_joined", src))

        spec["heard"] = self.cur_tick
        spec["need_snap"] = True

    def _handle_spectator_heartbeat(self, src, msg):
        spec = self.spectators[src]
        spec["heard"] = self.cur_tick
        spec["next"] = msg.frame
        spec["need_snap"] = False

    def _send_spectators(self):
        good_frame, good_snapshot = self.last_good

        for addr, spec in list(self.spectators.items()):
            if self.cur_tick - spec["heard"] > HEARTBEAT_TIMEOUT:
                del self.spectators[addr]
                self.events.append((self.cur_tick, "spectator_left", addr))
                continue

            self.transport.send(addr, Heartbeat(REFEREE_SENDER, self.state.frame))

            # New, or too far behind for the inputs we still keep: start from a checkpoint.
            if spec["need_snap"] or spec["next"] < good_frame - SPECTATOR_HISTORY:
                if spec["snap"] is None or self.cur_tick - spec["snap"] >= RESEND_AFTER:
                    self.transport.send(addr, SpectatorFrame(good_frame, good_snapshot))
                    spec["snap"] = self.cur_tick
                continue

            start = spec["next"]
            frames = []
            for frame in range(start, start + SPECTATOR_BATCH):
                pair = (self.inputs[0].get(frame), self.inputs[1].get(frame))
                if pair[0] is None or pair[1] is None:
                    break
                frames.append(pair)
            if frames:
                feed = SpectatorFeed(
                    start,
                    tuple(pair[0] for pair in frames),
                    tuple(pair[1] for pair in frames),
                )
                self.transport.send(addr, feed)

    def _pid_of(self, addr):
        for pid, player_addr in self.players.items():
            if player_addr == addr:
                return pid
        return None

    def _handle_join(self, src):
        if self.mode == "RUNNING":
            self._handle_rejoin(src)
            return

        pid = self._pid_of(src)

        if pid is None:
            free = [p for p in PLAYERS if p not in self.players]
            if not free:
                return  # the match is full
            pid = free[0]
            self.players[pid] = src
            self.events.append((self.cur_tick, "joined", pid, src))

        self.last_heard[pid] = self.cur_tick

        if len(self.players) == len(PLAYERS):
            self._send(pid, Peer(pid, *self.players[1 - pid]))

    def _is_silent(self, pid):
        return self.cur_tick - self.last_seen[pid] > HEARTBEAT_TIMEOUT

    def _handle_rejoin(self, src):
        pid = self._pid_of(src)

        if self.rejoin is not None:
            if pid == self.rejoin["pid"]:
                self._send_peers(pid)
            return

        if pid is None:
            candidates = [
                p
                for p in PLAYERS
                if self._is_silent(p) and self.players[p][0] == src[0]
            ]
            if not candidates:
                return
            pid = candidates[0]
            self.players[pid] = src
        elif not self._is_silent(pid):
            return

        self.last_heard[pid] = self.cur_tick
        snapshot = self.state.snapshot()
        frame = snapshot[0]

        for player_inputs in self.inputs.values():
            for f in [f for f in player_inputs if f >= frame + INPUT_DELAY]:
                del player_inputs[f]
        self.pending.clear()
        self.repair = None

        self.last_good = (frame, snapshot)
        self.verdicts[frame] = 0
        self._prune()

        self.rejoin = {
            "pid": pid,
            "frame": frame,
            "snap": snapshot,
            "started": self.cur_tick,
            "waiting": set(PLAYERS),
            "sent": {p: self.cur_tick for p in PLAYERS},
        }
        self.events.append((self.cur_tick, "rejoined", pid, src))

        self._send_peers(pid)
        for p in PLAYERS:
            self._send(p, StateSnapshot(frame, snapshot))

    def _send_peers(self, pid):
        self._send(pid, Peer(pid, *self.players[1 - pid]))
        self._send(1 - pid, Peer(1 - pid, *self.players[pid]))

    def _service_rejoin(self):
        rejoin = self.rejoin
        if rejoin is None:
            return

        if self.cur_tick - rejoin["started"] > HEARTBEAT_TIMEOUT:
            self.rejoin = None
            return

        for p in rejoin["waiting"]:
            if self.cur_tick - rejoin["sent"][p] >= RESEND_AFTER:
                self._send(p, StateSnapshot(rejoin["frame"], rejoin["snap"]))
                rejoin["sent"][p] = self.cur_tick

    def _finish_rejoin(self):
        pid = self.rejoin["pid"]
        self.rejoin = None
        self.pending.clear()
        self.started_players.clear()
        self.events.append((self.cur_tick, "resumed", pid))

    def _drop_missing(self):
        for pid in list(self.players):
            if self.cur_tick - self.last_heard[pid] > HEARTBEAT_TIMEOUT:
                del self.players[pid]
                self.last_seen = {p: 0 for p in PLAYERS}
                self.events.append((self.cur_tick, "left", pid))

    def _mark_seen(self, pid):
        if pid not in PLAYERS:
            return False
        self.last_seen[pid] = self.cur_tick
        return True

    def _handle_input(self, msg):
        if not self._mark_seen(msg.sender):
            return

        self.started_players.add(msg.sender)

        player_inputs = self.inputs[msg.sender]
        minimum_accepted_frame = self.last_good[0]

        for i, bits in enumerate(msg.bits):
            frame = msg.start + i
            if frame >= minimum_accepted_frame:
                player_inputs.setdefault(frame, bits)

    def _handle_checksum(self, msg):
        if not self._mark_seen(msg.sender):
            return
        frame = msg.frame
        if frame <= self.last_good[0]:
            if frame in self.verdicts:
                self._send(msg.sender, Verdict(frame, self.verdicts[frame]))
            else:
                self._send(msg.sender, Verdict(self.last_good[0], 0))
            return
        self.pending.setdefault(frame, {})[msg.sender] = msg.value

    def _handle_state_snapshot(self, msg):
        repair = self.repair

        if repair is None:
            return
        if repair["kind"] != "pull":
            return

        requested_frame = repair["frame"]

        if msg.frame != requested_frame:
            return

        snapshot = msg.state
        self.state.restore(snapshot)

        for checkpoint_frame in list(self.own):
            if checkpoint_frame > requested_frame:
                del self.own[checkpoint_frame]

        self.own[requested_frame] = (checksum_snapshot(snapshot), snapshot)

        repair["good"] = snapshot
        self._finish_repair()

    def _handle_ack(self, msg):
        rejoin = self.rejoin
        if rejoin is not None:
            if msg.frame == rejoin["frame"] and msg.sender in rejoin["waiting"]:
                self._mark_seen(msg.sender)
                rejoin["waiting"].discard(msg.sender)
                if not rejoin["waiting"]:
                    self._finish_rejoin()
            return

        repair = self.repair
        if repair is None or repair["kind"] == "pull" or msg.frame != repair["frame"]:
            return
        self._mark_seen(msg.sender)
        repair["waiting"].discard(msg.sender)
        if not repair["waiting"]:
            self._finish_repair()

    def _advance(self):
        if self.repair is not None and self.repair["kind"] == "pull":
            return

        state = self.state
        while True:
            input0 = self.inputs[0].get(state.frame)
            input1 = self.inputs[1].get(state.frame)

            if input0 is None or input1 is None:
                break

            state.step((input0, input1))

            if state.frame % CHECKSUM_INTERVAL == 0:
                snap = state.snapshot()
                self.own[state.frame] = (checksum_snapshot(snap), snap)

    def _vote(self):
        if self.repair is not None or not self.pending:
            return

        frame = min(self.pending)
        player_reports = self.pending[frame]

        if 0 not in player_reports or 1 not in player_reports:
            return
        if frame not in self.own:
            return

        referee_checksum, referee_snapshot = self.own[frame]
        player0_checksum, player1_checksum = player_reports[0], player_reports[1]

        # All three agree; accept
        if (
            player0_checksum == referee_checksum
            and player1_checksum == referee_checksum
        ):
            self._verdict(frame, 0)
            self.pending.pop(frame, None)
            self.last_good = (frame, referee_snapshot)
            self.verdicts[frame] = 0
            self._prune()
            return

        # The referee agrees with player 0, so correct player 1
        if player0_checksum == referee_checksum:
            wrong_player_mask = 1 << 1
            self._start_push(
                frame,
                wrong_player_mask,
                referee_snapshot,
                targets=[1],
            )
            return

        # The referee agrees with player 1, so correct player 0
        if player1_checksum == referee_checksum:
            wrong_player_mask = 1 << 0
            self._start_push(
                frame,
                wrong_player_mask,
                referee_snapshot,
                targets=[0],
            )
            return

        # The players agree with each other, but not with the referee.
        # Ask a player for its snapshot so the referee can repair.
        if player0_checksum == player1_checksum:
            self._start_pull(frame)
            return

        # No pair agrees. Roll everyone back to the last known-good checkpoint.
        self._start_rollback(frame)

    def _finish_repair(self):
        repair = self.repair
        self.repair = None

        frame = repair["frame"]
        repair_kind = repair["kind"]

        if repair_kind == "rollback":
            self.pending.clear()
        else:
            self.pending.pop(frame, None)

            players_to_drop = repair["drop"]
            for reports_for_frame in self.pending.values():
                for player_id in players_to_drop:
                    reports_for_frame.pop(player_id, None)

            self.last_good = (frame, repair["good"])
            self.verdicts[frame] = repair["mask"]

        self.events.append((self.cur_tick, "repaired", frame, repair_kind))
        self._prune()

    def _service_repair(self):
        repair = self.repair
        if repair is None:
            return

        for player_id in list(repair["waiting"]):
            last_sent_tick = repair["sent"][player_id]
            ticks_since_last_send = self.cur_tick - last_sent_tick

            if ticks_since_last_send < RESEND_AFTER:
                continue

            if repair["kind"] == "pull":
                # This player did not send the requested snapshot.
                #  Try the other player instead.
                other_player = 1 - player_id
                repair["waiting"] = {other_player}
                self._pull(other_player)
            else:
                # A push or rollback snapshot was not acknowledged.
                self._push(player_id)

    def _prune(self):
        last_good_frame = self.last_good[0]
        oldest_input = last_good_frame - SPECTATOR_HISTORY

        for player_inputs in self.inputs.values():
            for frame in [frame for frame in player_inputs if frame < oldest_input]:
                del player_inputs[frame]
        for frame in [frame for frame in self.own if frame < last_good_frame]:
            del self.own[frame]
        for frame in [
            frame for frame in self.verdicts if frame < last_good_frame - HISTORY
        ]:
            del self.verdicts[frame]

    def _verdict(self, frame, mask):
        self.events.append((self.cur_tick, "verdict", frame, mask))
        for pid in PLAYERS:
            self._send(pid, Verdict(frame, mask))

    def _start_push(self, frame, wrong_mask, referee_snapshot, targets):
        self._verdict(frame, wrong_mask)

        self.repair = {
            "kind": "push",
            "frame": frame,
            "snap": referee_snapshot,
            "good": referee_snapshot,
            "mask": wrong_mask,
            "waiting": set(targets),
            "drop": tuple(targets),
            "sent": {},
        }

        for pid in targets:
            self._push(pid)

    def _start_pull(self, frame):
        referee_wrong_mask = 1 << 2
        self._verdict(frame, referee_wrong_mask)

        self.repair = {
            "kind": "pull",
            "frame": frame,
            "good": None,
            "mask": referee_wrong_mask,
            "waiting": {0},  # Request from player 0 first
            "drop": (),
            "sent": {},
        }

        self._pull(0)

    def _start_rollback(self, frame):
        self._verdict(frame, ALL_WRONG)

        last_good_frame, last_good_snapshot = self.last_good
        self.state.restore(last_good_snapshot)

        later_checkpoints = [
            checkpoint_frame
            for checkpoint_frame in self.own
            if checkpoint_frame > last_good_frame
        ]
        for checkpoint_frame in later_checkpoints:
            del self.own[checkpoint_frame]

        self.pending.clear()

        self.repair = {
            "kind": "rollback",
            "frame": last_good_frame,
            "snap": last_good_snapshot,
            "good": last_good_snapshot,
            "mask": ALL_WRONG,
            "waiting": set(PLAYERS),
            "drop": PLAYERS,
            "sent": {},
        }

        for pid in PLAYERS:
            self._push(pid)

    def _push(self, pid):
        repair = self.repair
        self._send(pid, StateSnapshot(repair["frame"], repair["snap"]))
        repair["sent"][pid] = self.cur_tick

    def _pull(self, pid):
        repair = self.repair
        self._send(pid, StateRequest(repair["frame"]))
        repair["sent"][pid] = self.cur_tick

    def _send(self, pid, msg):
        addr = self.players.get(pid)
        if addr is not None:  # not joined yet
            self.transport.send(addr, msg)

    def _watchdog(self):
        silent = [pid for pid in PLAYERS if self._is_silent(pid)]
        if not silent:
            self.silent_since = None
            return

        if self.silent_since is None:
            self.silent_since = self.cur_tick
            self.events.append((self.cur_tick, "silent", tuple(silent)))

        waited = self.cur_tick - self.silent_since

        if waited > RECONNECT_WINDOW:
            for pid in PLAYERS:
                if pid not in silent:
                    self._send(pid, Stop(STOP_OPPONENT_LEFT))
            self.events.append((self.cur_tick, "stopped", tuple(silent)))
            self.stopped = True
            return

        if waited % RESEND_AFTER == 0:
            for pid in PLAYERS:
                if pid not in silent:
                    self._send(pid, Stop(STOP_PAUSE))

    def _send_heartbeats(self):
        heartbeat = Heartbeat(REFEREE_SENDER, self.state.frame)
        for pid in PLAYERS:
            self._send(pid, heartbeat)