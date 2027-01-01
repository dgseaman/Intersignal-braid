"""Request-local cancellation for blocking urllib calls, including header waits."""
import contextvars
import socket
import threading
import weakref
from contextlib import contextmanager

_current = contextvars.ContextVar('observe_cancel', default=None)


class Cancelled(RuntimeError):
    pass


class Cancellation:
    def __init__(self):
        self.stopped = threading.Event()
        self.lock = threading.Lock()
        self.sockets = weakref.WeakSet()

    def check(self):
        if self.stopped.is_set():
            raise Cancelled('Comparison stopped.')

    def watch(self, sock):
        with self.lock:
            self.check()
            self.sockets.add(sock)

    def cancel(self):
        self.stopped.set()
        with self.lock:
            for sock in list(self.sockets):
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    @contextmanager
    def active(self):
        token = _current.set(self)
        try:
            self.check()
            yield
        finally:
            _current.reset(token)


def checked_connection(base):
    class Connection(base):
        def connect(self):
            signal = _current.get()
            if signal:
                signal.check()
            super().connect()
            if signal:
                try:
                    signal.watch(self.sock)
                except Cancelled:
                    self.close()
                    raise
    return Connection
