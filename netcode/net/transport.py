import random
import socket

from .messages import WireError, decode, encode


class LocalTransport:
    """One node's mailbox in a LocalNetwork."""

    def __init__(self, net, addr):
        self._net = net
        self.addr = addr
        self._inbox = []

    def send(self, dst, msg):
        self._net._send(self.addr, dst, msg)

    def add_peer(self, addr):
        """No address filtering in the simulated network."""

    def poll_from(self):
        """Return (and clear) all arrived messages as (sender address, message)."""
        msgs, self._inbox = self._inbox, []
        return msgs

    def poll(self):
        """Return (and clear) all messages that have arrived."""
        return [msg for _, msg in self.poll_from()]


class LocalNetwork:
    """
    For now the distributed functionality is simulated like this.

    latency: ticks from send to delivery (1 = delivered on the next tick())
    loss:    probability that a message is dropped (seeded, so runs are repeatable)
    wire:    pass every message through encode()/decode(), so the real wire format is tested
    """

    def __init__(self, latency=1, loss=0.0, seed=0, wire=False):
        self._now = 0
        self._in_flight = []
        self._boxes = {}
        self._latency = latency
        self._loss = loss
        self._wire = wire
        self._rng = random.Random(seed)

    def register(self, addr):
        t = LocalTransport(self, addr)
        self._boxes[addr] = t
        return t

    def _send(self, src, dst, msg):
        if self._loss and self._rng.random() < self._loss:
            return
        if self._wire:
            msg = decode(encode(msg))
        self._in_flight.append((self._now + self._latency, src, dst, msg))

    def tick(self):
        self._now += 1
        due = [m for m in self._in_flight if m[0] <= self._now]
        self._in_flight = [m for m in self._in_flight if m[0] > self._now]
        for _, src, dst, msg in due:
            box = self._boxes.get(dst)
            if box is not None:
                box._inbox.append((src, msg))


class UdpTransport:
    MAX_PER_POLL = 200

    def __init__(self, bind_addr, peers=None):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(bind_addr)
        self.sock.setblocking(False)
        self.addr = self.sock.getsockname()
        self.peers = None if peers is None else set(peers)

    def set_peers(self, peers):
        self.peers = None if peers is None else set(peers)

    def add_peer(self, addr):
        if self.peers is not None:
            self.peers.add(addr)

    def send(self, dst, msg):
        try:
            self.sock.sendto(encode(msg), dst)
        except OSError:
            pass

    def poll_from(self):
        msgs = []
        for _ in range(self.MAX_PER_POLL):
            try:
                data, src = self.sock.recvfrom(2048)
            except BlockingIOError:
                break
            except ConnectionResetError:
                continue
            except OSError:
                break
            if self.peers is not None and src not in self.peers:
                continue
            try:
                msgs.append((src, decode(data)))
            except WireError:
                continue
        return msgs

    def poll(self):
        return [msg for _, msg in self.poll_from()]

    def close(self):
        self.sock.close()