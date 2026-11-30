"""
Referee node runs its own copy of the game from both players inputs, compares checksums every
CHECK_INTERVAL frames and repairs whichever player is wrong and notices if a player goes silent.

"""
from ..net.config import (
    ALL_WRONG, CHECKSUM_INTERVAL, HEARTBEAT_TIMEOUT, HISTORY, INPUT_DELAY,
    RECONNECT_WINDOW, REFEREE_BIT, RESEND_AFTER, STOP_TIMEOUT,
)
from ..net.messages import (
    Checksum, Heartbeat, Input, StateAck, StateRequest, StateSnapshot, Stop, Verdict,
)
from game.simulation import GameState, checksum_snapshot
 
PLAYERS = (0, 1)
 
 
class RefereeNode:
    def __init__(self, transport, players, state=None):
        self.transport = transport
        self.players = players          # {0: addr, 1: addr}
        self.state = state if state is not None else GameState()
        self.now = 0                    # tick counter, so the node needs no wall clock
 
        self.inputs = {p: {f: 0 for f in range(INPUT_DELAY)} for p in PLAYERS}
 
        self.own = {}                   # checkpoint frame -> (checksum, snapshot) from referees own sim
        self.pending = {}               # checkpoint frame -> {pid: checksum} reported by players
        self.last_good = (self.state.frame, self.state.snapshot())  # last checkpoint a majority agreed on
        self.verdicts = {}              # recent checkpoint frame -> wrong_mask (re-sent on request)
        self.repair = None              # the repair in progress, if any
 
        self.last_seen = {p: 0 for p in PLAYERS}
        self.silent_since = None
        self.stopped = False
        self.events = []
 
    @property
    def paused(self):
        return self.silent_since is not None
 
    def tick(self):
        if self.stopped:
            return
        self.now += 1
        self._receive()
        self._watchdog()
        self._advance()
        self._vote()
        self._service_repair()
 
    # eceiving
    def _receive(self):
        for msg in self.transport.poll():
            if isinstance(msg, Input):
                self._on_input(msg)
            elif isinstance(msg, Checksum):
                self._on_checksum(msg)
            elif isinstance(msg, Heartbeat):
                self._seen(msg.sender)
            elif isinstance(msg, StateSnapshot):
                self._on_snapshot(msg)
            elif isinstance(msg, StateAck):
                self._on_ack(msg)
 
    def _seen(self, pid):
        if pid not in PLAYERS:
            return False
        self.last_seen[pid] = self.now
        return True
 
    def _on_input(self, msg):
        if not self._seen(msg.sender):
            return
        box = self.inputs[msg.sender]
        floor = self.last_good[0]
        for i, bits in enumerate(msg.bits):
            f = msg.start + i
            if f >= floor:
                box.setdefault(f, bits)
 
    def _on_checksum(self, msg):
        if not self._seen(msg.sender):
            return
        f = msg.frame
        if f <= self.last_good[0]:
            if f in self.verdicts:
                self._send(msg.sender, Verdict(f, self.verdicts[f]))
            return
        self.pending.setdefault(f, {})[msg.sender] = msg.value
 
    def _on_snapshot(self, msg):
        r = self.repair
        if r is None or r["kind"] != "pull" or msg.frame != r["frame"]:
            return
        f = r["frame"]
        self.state.restore(msg.state)

        for g in [g for g in self.own if g > f]:
            del self.own[g]
        self.own[f] = (checksum_snapshot(msg.state), msg.state)
        r["good"] = msg.state
        self._finish_repair()
 
    def _on_ack(self, msg):
        r = self.repair
        if r is None or r["kind"] == "pull" or msg.frame != r["frame"]:
            return
        self._seen(msg.sender)
        r["waiting"].discard(msg.sender)
        if not r["waiting"]:
            self._finish_repair()
 
    # simulation
    def _advance(self):
        if self.repair is not None and self.repair["kind"] == "pull":
            return
        s = self.state
        while True:
            i0 = self.inputs[0].get(s.frame)
            i1 = self.inputs[1].get(s.frame)
            if i0 is None or i1 is None:
                break
            s.step((i0, i1))
            if s.frame % CHECKSUM_INTERVAL == 0:
                snap = s.snapshot()
                self.own[s.frame] = (checksum_snapshot(snap), snap)
 
    # voting
    def _vote(self):
        if self.repair is not None or not self.pending:
            return
        f = min(self.pending)
        got = self.pending[f]
        if len(got) < 2 or f not in self.own:
            return
        mine, snap = self.own[f]
        a, b = got[0], got[1]
 
        if a == mine and b == mine:
            self._verdict(f, 0)
            self.pending.pop(f)
            self.last_good = (f, snap)
            self.verdicts[f] = 0
            self._prune()
        elif a == mine:
            self._start_push(f, 1 << 1, snap, [1])
        elif b == mine:
            self._start_push(f, 1 << 0, snap, [0])
        elif a == b:
            self._start_pull(f)
        else:
            self._start_rollback(f)
 
    def _start_push(self, f, mask, snap, targets):
        self._verdict(f, mask)
        self.repair = {"kind": "push", "frame": f, "snap": snap, "good": snap, "mask": mask,
                       "waiting": set(targets), "drop": tuple(targets), "sent": {}}
        for pid in targets:
            self._push(pid)
 
    def _start_pull(self, f):
        self._verdict(f, REFEREE_BIT)
        self.repair = {"kind": "pull", "frame": f, "good": None, "mask": REFEREE_BIT,
                       "waiting": {0}, "drop": (), "sent": {}}
        self._pull(0)
 
    def _start_rollback(self, f):
        self._verdict(f, ALL_WRONG)
        lf, snap = self.last_good
        self.state.restore(snap)
        for g in [g for g in self.own if g > lf]:
            del self.own[g]
        self.pending.clear()
        self.repair = {"kind": "rollback", "frame": lf, "snap": snap, "good": snap,
                       "mask": ALL_WRONG, "waiting": set(PLAYERS), "drop": PLAYERS, "sent": {}}
        for pid in PLAYERS:
            self._push(pid)
 
    def _finish_repair(self):
        r, self.repair = self.repair, None
        f = r["frame"]
        if r["kind"] == "rollback":
            self.pending.clear()
        else:
            self.pending.pop(f, None)
            for got in self.pending.values():
                for pid in r["drop"]:
                    got.pop(pid, None)
            self.last_good = (f, r["good"])
            self.verdicts[f] = r["mask"]
        self.events.append((self.now, "repaired", f, r["kind"]))
        self._prune()
 
    def _service_repair(self):
        r = self.repair
        if r is None:
            return
        for pid in list(r["waiting"]):
            if self.now - r["sent"][pid] >= RESEND_AFTER:
                if r["kind"] == "pull":
                    r["waiting"] = {1 - pid}
                    self._pull(1 - pid)
                else:
                    self._push(pid)
 
    def _push(self, pid):
        r = self.repair
        self._send(pid, StateSnapshot(r["frame"], r["snap"]))
        r["sent"][pid] = self.now
 
    def _pull(self, pid):
        r = self.repair
        self._send(pid, StateRequest(r["frame"]))
        r["sent"][pid] = self.now
 
    # misc
    def _verdict(self, f, mask):
        self.events.append((self.now, "verdict", f, mask))
        for pid in PLAYERS:
            self._send(pid, Verdict(f, mask))
 
    def _send(self, pid, msg):
        self.transport.send(self.players[pid], msg)
 
    def _prune(self):
        floor = self.last_good[0]
        for box in self.inputs.values():
            for f in [f for f in box if f < floor]:
                del box[f]
        for f in [f for f in self.own if f < floor]:
            del self.own[f]
        for f in [f for f in self.verdicts if f < floor - HISTORY]:
            del self.verdicts[f]
 
    def _watchdog(self):
        silent = [p for p in PLAYERS if self.now - self.last_seen[p] > HEARTBEAT_TIMEOUT]
        if not silent:
            self.silent_since = None
            return
        if self.silent_since is None:
            self.silent_since = self.now
            self.events.append((self.now, "silent", tuple(silent)))
        elif self.now - self.silent_since > RECONNECT_WINDOW:
            for p in PLAYERS:
                if p not in silent:
                    self._send(p, Stop(STOP_TIMEOUT))
            self.events.append((self.now, "stopped", tuple(silent)))
            self.stopped = True
 