import socket

from .messages import WireError, decode, encode


class LocalTransport:
    """One node's mailbox in a LocalNetwork."""

    def __init__(self, net, addr):
        self._net = net
        self.addr = addr
        self._inbox = []

    def send(self, dst, msg):
        self._net._send(dst, msg)

    def poll(self):
        """Return (and clear) all messages that have arrived."""
        msgs, self._inbox = self._inbox, []
        return msgs


class LocalNetwork:
    """For now the distributed functionality is simulated like this."""

    def __init__(self):
        self._now = 0
        self._in_flight = []
        self._boxes = {}

    def register(self, addr):
        t = LocalTransport(self, addr)
        self._boxes[addr] = t
        return t

    def _send(self, dst, msg):
        self._in_flight.append((self._now, dst, msg))

    def tick(self):
        self._now += 1
        due = [m for m in self._in_flight if m[0] < self._now]
        self._in_flight = [m for m in self._in_flight if m[0] >= self._now]
        for _, dst, msg in due:
            box = self._boxes.get(dst)
            if box is not None:
                box._inbox.append(msg)


class UdpTransport:
    MAX_PER_POLL = 1000

    def __init__(self, bind_addr, peers=None):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(bind_addr)
        self.sock.setblocking(False)
        self.addr = self.sock.getsockname()
        self.peers = None if peers is None else set(peers)

    def set_peers(self, peers):
        self.peers = None if peers is None else set(peers)

    def send(self, dst, msg):
        try:
            self.sock.sendto(encode(msg), dst)
        except OSError:
            pass

    def poll(self):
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
                msgs.append(decode(data))
            except WireError:
                continue
        return msgs

    def close(self):
        self.sock.close()
