"""Chooses which track to play from next."""

import random

from radjyes.beats import match_rate
from radjyes.library import Library
from radjyes.models import Track
from radjyes.popularity import boosts

# Not always, or tracks at unusual tempos would hardly ever be heard.
MATCH_PROBABILITY = 0.7


class RandomSelector:
    """Picks at random, leaning towards tracks that are clicked or can be beat matched."""

    def __init__(self, library: Library, max_tempo_change: float = 0, click_boost: float = 1):
        """click_boost: how much likelier clicks can make a track. 1 ignores them."""
        self._library = library
        self._max_tempo_change = max_tempo_change
        self._click_boost = click_boost
        self._last_id: str | None = None

    def next_track(self, bpm: float | None = None) -> Track | None:
        """One to play from, out of the half that have waited longest for that.

        Tracks that are clicked a lot have less of a wait.

        bpm: the tempo now playing, if it has one.
        """
        tracks = self._tracks()
        boost = self._boosts()
        half = max(1, len(tracks) // 2)
        ready = [
            track for place, track in enumerate(tracks)
            if place < half or (len(tracks) - place) * boost.get(track.id, 1) > len(tracks) - half
        ]
        track = self._choose(ready, bpm, boost)
        if track:
            self._library.mark_played(track)
            self._last_id = track.id
        return track

    def layer_track(self, bpm: float | None = None) -> Track | None:
        """One to play on top of the last one chosen. None if there is no other."""
        track = self._choose(self._tracks(), bpm, self._boosts())
        return track if track and track.id != self._last_id else None

    def _tracks(self) -> list[Track]:
        self._library.match_files()
        return self._library.tracks()

    def _boosts(self) -> dict[str, float]:
        return boosts(self._library.play_and_click_counts(), self._click_boost)

    def _choose(
        self, choices: list[Track], bpm: float | None, boost: dict[str, float]
    ) -> Track | None:
        if not choices:
            return None
        choices = [t for t in choices if t.id != self._last_id] or choices
        if bpm and self._max_tempo_change and random.random() < MATCH_PROBABILITY:
            choices = [t for t in choices if self._matches(t, bpm)] or choices
        # A track can arrive just after they were counted.
        return random.choices(choices, [boost.get(t.id, 1) for t in choices])[0]

    def _matches(self, track: Track, bpm: float) -> bool:
        if track.beats is None:
            return False
        return match_rate(track.beats.bpm, bpm, self._max_tempo_change) is not None
