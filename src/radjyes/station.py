"""Keeps the station on air: mixer to encoder to hub, in real time."""

import logging
import threading
import time
from collections import deque

from radjyes.audio import BYTES_PER_SECOND, Mp3Encoder
from radjyes.hub import Hub
from radjyes.mixer import Mixer, NextTrack
from radjyes.models import Track

log = logging.getLogger(__name__)

HISTORY_LENGTH = 20
MAX_LATENESS_SECONDS = 2


class Station:
    def __init__(
        self,
        mixer: Mixer,
        next_track: NextTrack,
        hub: Hub,
        bitrate_kbps: int,
        listener_delay: float = 0,
    ):
        """
        listener_delay: how many seconds behind the mixer listeners are, so that
        tracks are shown when they are heard.
        """
        self._mixer = mixer
        self._next_track = next_track
        self._hub = hub
        self._bitrate_kbps = bitrate_kbps
        self._listener_delay = listener_delay
        self._lock = threading.Lock()
        self._announced: Track | None = None
        self._upcoming: deque[tuple[float, Track | None]] = deque()
        self._now_playing: Track | None = None
        self._history: deque[Track] = deque(maxlen=HISTORY_LENGTH)

    @property
    def now_playing(self) -> Track | None:
        with self._lock:
            self._catch_up()
            return self._now_playing

    @property
    def history(self) -> list[Track]:
        """Tracks that have finished, latest first."""
        with self._lock:
            self._catch_up()
            return list(self._history)

    def run(self, stop: threading.Event) -> None:
        """Broadcast until stopped, starting again if anything breaks."""
        while not stop.is_set():
            try:
                self._broadcast(stop)
            except Exception:
                log.exception("broadcast interrupted, restarting")
                stop.wait(1)

    def _broadcast(self, stop: threading.Event) -> None:
        encoder = Mp3Encoder(self._bitrate_kbps)
        publisher = threading.Thread(target=self._publish, args=(encoder,), daemon=True)
        publisher.start()
        blocks = self._mixer.mix(self._next_track)
        try:
            due = time.monotonic()
            for block in blocks:
                self._announce(block.track)
                encoder.write(block.pcm)
                due += len(block.pcm) / BYTES_PER_SECOND
                wait = due - time.monotonic()
                if wait < -MAX_LATENESS_SECONDS:
                    due = time.monotonic()  # Don't rush to catch up after a stall.
                if stop.wait(max(0, wait)):
                    return
        finally:
            blocks.close()
            encoder.close()
            publisher.join()

    def _publish(self, encoder: Mp3Encoder) -> None:
        for chunk in encoder.output():
            self._hub.publish(chunk)

    def _announce(self, track: Track | None) -> None:
        if track == self._announced:
            return
        self._announced = track
        if track:
            log.info("now playing %s (%s)", track.title, track.id)
        with self._lock:
            self._upcoming.append((time.monotonic() + self._listener_delay, track))
            self._catch_up()

    def _catch_up(self) -> None:
        """Apply the announcements that listeners have reached by now."""
        while self._upcoming and self._upcoming[0][0] <= time.monotonic():
            if self._now_playing:
                self._history.appendleft(self._now_playing)
            self._now_playing = self._upcoming.popleft()[1]
