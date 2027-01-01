"""Decides what the station plays: whole tracks, and bursts of snippets between."""

import random

from radjyes.cues import Cue, snippet
from radjyes.selector import RandomSelector

CUT_SECONDS = 0.02  # just enough not to click
BLEND_SECONDS = 0.5


class Programme:
    def __init__(
        self,
        selector: RandomSelector,
        crossfade_seconds: float,
        whole_tracks: bool = True,
        burst_snippets: tuple[int, int] = (0, 0),
        snippet_seconds: tuple[float, float] = (3, 15),
    ):
        """
        whole_tracks: False for nothing but snippets.
        burst_snippets: fewest and most to play after each whole track.
        snippet_seconds: shortest and longest.
        """
        self._selector = selector
        self._crossfade_seconds = crossfade_seconds
        self._whole_tracks = whole_tracks
        self._burst_snippets = burst_snippets
        self._snippet_seconds = snippet_seconds
        self._snippets_left = 0

    def next_cue(self, bpm: float | None = None) -> Cue | None:
        """bpm: the tempo now playing, if it has one."""
        if self._snippets_left or not self._whole_tracks:
            self._snippets_left = max(0, self._snippets_left - 1)
            return self._snippet(bpm)
        track = self._selector.next_track(bpm)
        if track is None:
            return None
        self._snippets_left = random.randint(*self._burst_snippets)
        return Cue(track, fade_seconds=self._crossfade_seconds)

    def _snippet(self, bpm: float | None) -> Cue | None:
        track = self._selector.snippet_track(bpm)
        if track is None:
            return None
        fades = (CUT_SECONDS, BLEND_SECONDS, self._crossfade_seconds)
        fade = random.choices(fades, weights=(2, 1, 1))[0]
        return snippet(track, random.uniform(*self._snippet_seconds), fade)
