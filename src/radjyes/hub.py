"""Hands the encoded stream to however many listeners there are."""

import queue
import threading
from collections import deque
from collections.abc import Iterator


class Hub:
    def __init__(self, burst_bytes: int, max_lag_bytes: int):
        """
        burst_bytes: recent audio sent to a new listener so playback starts at once.
        max_lag_bytes: a listener this far behind is dropped.
        """
        self._burst_bytes = burst_bytes
        self._max_lag_bytes = max_lag_bytes
        self._recent: deque[bytes] = deque()
        self._recent_size = 0
        self._listeners: set[_Listener] = set()
        self._lock = threading.Lock()

    @property
    def listener_count(self) -> int:
        with self._lock:
            return len(self._listeners)

    def publish(self, chunk: bytes) -> None:
        with self._lock:
            self._recent.append(chunk)
            self._recent_size += len(chunk)
            while self._recent_size - len(self._recent[0]) >= self._burst_bytes:
                self._recent_size -= len(self._recent.popleft())
            for listener in list(self._listeners):
                if listener.pending > self._max_lag_bytes:
                    self._listeners.discard(listener)
                    listener.end()
                else:
                    listener.put(chunk)

    def listen(self) -> Iterator[bytes]:
        """Yield the stream from about now until the listener is dropped."""
        listener = _Listener()
        with self._lock:
            for chunk in self._recent:
                listener.put(chunk)
            self._listeners.add(listener)
        try:
            while chunk := listener.get():
                yield chunk
        finally:
            with self._lock:
                self._listeners.discard(listener)

    def close(self) -> None:
        with self._lock:
            for listener in self._listeners:
                listener.end()
            self._listeners.clear()


class _Listener:
    def __init__(self):
        self._queue: queue.SimpleQueue[bytes] = queue.SimpleQueue()
        self._lock = threading.Lock()
        self.pending = 0

    def put(self, chunk: bytes) -> None:
        with self._lock:
            self.pending += len(chunk)
        self._queue.put(chunk)

    def get(self) -> bytes:
        chunk = self._queue.get()
        with self._lock:
            self.pending -= len(chunk)
        return chunk

    def end(self) -> None:
        self._queue.put(b"")
