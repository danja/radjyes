"""Chooses which track to play from next."""

import random

from radjyes.beats import match_rate
from radjyes.library import Library
from radjyes.models import Track

# Not always, or tracks at unusual tempos would hardly ever be heard.
MATCH_PROBABILITY = 0.7


class RandomSelector:
    """Picks at random, leaning towards tracks that can be beat matched."""

    def __init__(self, library: Library, max_tempo_change: float = 0):
        self._library = library
        self._max_tempo_change = max_tempo_change
        self._last_id: str | None = None

    def next_track(self, bpm: float | None = None) -> Track | None:
        """One to play whole, from the half that have waited longest for that.

        bpm: the tempo now playing, if it has one.
        """
        tracks = self._tracks()
        track = self._choose(tracks[: max(1, len(tracks) // 2)], bpm)
        if track:
            self._library.mark_played(track)
        return track

    def snippet_track(self, bpm: float | None = None) -> Track | None:
        """One to play part of, from all of them. This doesn't count as played."""
        return self._choose(self._tracks(), bpm)

    def _tracks(self) -> list[Track]:
        self._library.match_files()
        return self._library.tracks()

    def _choose(self, choices: list[Track], bpm: float | None) -> Track | None:
        if not choices:
            return None
        choices = [t for t in choices if t.id != self._last_id] or choices
        if bpm and self._max_tempo_change and random.random() < MATCH_PROBABILITY:
            choices = [t for t in choices if self._matches(t, bpm)] or choices
        track = random.choice(choices)
        self._last_id = track.id
        return track

    def _matches(self, track: Track, bpm: float) -> bool:
        if track.beats is None:
            return False
        return match_rate(track.beats.bpm, bpm, self._max_tempo_change) is not None
