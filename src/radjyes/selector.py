"""Chooses what to play next."""

import random

from radjyes.beats import match_rate
from radjyes.library import Library
from radjyes.models import Track

# Not always, or tracks at unusual tempos would hardly ever be heard.
MATCH_PROBABILITY = 0.7


class RandomSelector:
    """Picks at random from the half of the library heard least recently.

    Leans towards tracks that can be beat matched with the one before.
    """

    def __init__(self, library: Library, max_tempo_change: float = 0):
        self._library = library
        self._max_tempo_change = max_tempo_change

    def next_track(self, bpm: float | None = None) -> Track | None:
        """bpm: the tempo that the current track is playing at, if it has one."""
        self._library.match_files()
        tracks = self._library.tracks()
        if not tracks:
            return None
        choices = tracks[: max(1, len(tracks) // 2)]
        if bpm and self._max_tempo_change and random.random() < MATCH_PROBABILITY:
            choices = [t for t in choices if self._matches(t, bpm)] or choices
        track = random.choice(choices)
        self._library.mark_played(track)
        return track

    def _matches(self, track: Track, bpm: float) -> bool:
        if track.beats is None:
            return False
        return match_rate(track.beats.bpm, bpm, self._max_tempo_change) is not None
