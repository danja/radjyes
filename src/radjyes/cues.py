"""Decides which part of a track gets played."""

import random
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from radjyes.audio import BYTES_PER_SECOND, decode
from radjyes.models import Track

ATTEMPTS = 5
QUIET_DBFS = -45


@dataclass(frozen=True)
class Cue:
    """Where to start, and how long to play. None means to the end."""

    start: float = 0
    seconds: float | None = None


Cuer = Callable[[Track], Cue]


def whole_track(track: Track) -> Cue:
    return Cue()


class RandomSection:
    """Picks a random part of the track, avoiding quiet passages if it can."""

    def __init__(self, seconds: float):
        self._seconds = seconds

    def __call__(self, track: Track) -> Cue:
        if track.duration is None or track.duration <= self._seconds:
            return whole_track(track)
        best, best_level = None, 0.0
        for _ in range(ATTEMPTS):
            cue = Cue(random.uniform(0, track.duration - self._seconds), self._seconds)
            level = quietest_second(b"".join(decode(track.path, cue.start, cue.seconds)))
            if best is None or level > best_level:
                best, best_level = cue, level
            if level >= QUIET_DBFS:
                break
        return best


def quietest_second(pcm: bytes) -> float:
    """RMS level of the quietest whole second, in dBFS."""
    seconds = len(pcm) // BYTES_PER_SECOND
    if seconds == 0:
        return -np.inf
    samples = np.frombuffer(pcm[: seconds * BYTES_PER_SECOND], dtype="<f4")
    power = np.square(samples.reshape(seconds, -1), dtype=np.float64).mean(axis=1).min()
    return 10 * np.log10(power) if power > 0 else -np.inf
