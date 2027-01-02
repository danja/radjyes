"""Describes a stretch of a track to play, and finds good ones."""

import random
from dataclasses import dataclass

import numpy as np

from radjyes.audio import BYTES_PER_SECOND, decode
from radjyes.models import Track
from radjyes.transitions import Transition
from radjyes.treatments import Treatment

ATTEMPTS = 5
# Of either end, where the transitions are. Long pieces take a while to read in full.
CHECK_SECONDS = 10
QUIET_DBFS = -45
QUIET_BELOW_TRACK_DB = 20
# Start this long before a beat, so as not to miss the front of it.
LEAD_SECONDS = 0.03


@dataclass(frozen=True)
class Cue:
    """What to play of a track, and how to bring it in."""

    track: Track
    start: float = 0
    seconds: float | None = None  # None for all the rest of it
    fade_seconds: float = 0
    transition: Transition | None = None  # an effect to bring it in with
    treatment: Treatment | None = None
    layer: "Cue | None" = None  # to play on top, for no longer than this one


def piece(
    track: Track, seconds: float, fade_seconds: float, treatment: Treatment | None = None
) -> Cue:
    """A random part of the track, avoiding quiet passages if it can.

    It starts on a beat and lasts for whole beats, if the track has them. The fade
    comes on top of the length. All of the track, if it is too short to choose from.
    """
    if track.beats:
        seconds = max(1, round(seconds / track.beats.period)) * track.beats.period
    seconds += fade_seconds
    if treatment:
        seconds *= treatment.speed  # as it takes longer to play
    if track.duration is None or track.duration <= seconds:
        return Cue(track, fade_seconds=fade_seconds, treatment=treatment)

    quiet = track.loudness.lufs - QUIET_BELOW_TRACK_DB if track.loudness else QUIET_DBFS
    best, best_level = None, 0.0
    for _ in range(ATTEMPTS):
        start = _on_beat(track, random.uniform(0, track.duration - seconds))
        cue = Cue(track, start, seconds, fade_seconds, treatment=treatment)
        if seconds <= 2 * CHECK_SECONDS:
            checks = [(start, seconds)]
        else:
            last = start + seconds - CHECK_SECONDS
            checks = [(start, CHECK_SECONDS), (last, CHECK_SECONDS)]
        level = min(quietest_second(b"".join(decode(track.path, *part))) for part in checks)
        if best is None or level > best_level:
            best, best_level = cue, level
        if level >= quiet:
            break
    return best


def _on_beat(track: Track, time: float) -> float:
    """The last beat before a time, or else the first beat, less the lead."""
    if track.beats is None:
        return time
    first, period = track.beats.first, track.beats.period
    start = first + (time - first) // period * period - LEAD_SECONDS
    return start if start >= 0 else start + period


def quietest_second(pcm: bytes) -> float:
    """RMS level of the quietest whole second, in dBFS."""
    seconds = len(pcm) // BYTES_PER_SECOND
    if seconds == 0:
        return -np.inf
    samples = np.frombuffer(pcm[: seconds * BYTES_PER_SECOND], dtype="<f4")
    power = np.square(samples.reshape(seconds, -1), dtype=np.float64).mean(axis=1).min()
    return 10 * np.log10(power) if power > 0 else -np.inf
