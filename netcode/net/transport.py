import socket

from .messages import WireError, decode, encode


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
