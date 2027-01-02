"""Decides what the station plays: tracks, and bursts of snippets between."""

import random
from dataclasses import replace

from radjyes.cues import Cue, snippet
from radjyes.selector import RandomSelector
from radjyes.transitions import Transition
from radjyes.treatments import Treatment

CUT_SECONDS = 0.02  # just enough not to click
BLEND_SECONDS = 0.5
TRANSITION_WEIGHTS = {Transition.DUB_ECHO: 2, Transition.FILTER: 2}  # 1 for the others


class Programme:
    def __init__(
        self,
        selector: RandomSelector,
        crossfade_seconds: float,
        whole_tracks: bool = True,
        burst_snippets: tuple[int, int] = (0, 0),
        snippet_seconds: tuple[float, float] = (3, 15),
        treated_snippets: float = 0,
        layered_snippets: float = 0,
        transition_effects: float = 0,
        track_seconds: tuple[float, float] = (0, 0),
    ):
        """
        whole_tracks: False for nothing but snippets.
        burst_snippets: fewest and most to play after each whole track.
        snippet_seconds: shortest and longest.
        treated_snippets: how many to reverse, slow down and so on, from 0 to 1.
        layered_snippets: how many to play another on top of, from 0 to 1.
        transition_effects: how many transitions to use an effect for, from 0 to 1.
        track_seconds: how much of a track to play between bursts, at the least and the
            most. (0, 0) for all of it.
        """
        self._selector = selector
        self._crossfade_seconds = crossfade_seconds
        self._whole_tracks = whole_tracks
        self._burst_snippets = burst_snippets
        self._snippet_seconds = snippet_seconds
        self._treated_snippets = treated_snippets
        self._layered_snippets = layered_snippets
        self._transition_effects = transition_effects
        self._track_seconds = track_seconds
        self._snippets_left = 0

    def next_cue(self, bpm: float | None = None) -> Cue | None:
        """bpm: the tempo now playing, if it has one."""
        cue = self._next_plain_cue(bpm)
        if cue is None or random.random() >= self._transition_effects:
            return cue
        kinds = list(Transition)
        weights = [TRANSITION_WEIGHTS.get(kind, 1) for kind in kinds]
        kind = random.choices(kinds, weights)[0]
        fade = max(self._crossfade_seconds, BLEND_SECONDS) if kind.blends else CUT_SECONDS
        return replace(cue, transition=kind, fade_seconds=fade)

    def _next_plain_cue(self, bpm: float | None) -> Cue | None:
        if self._snippets_left or not self._whole_tracks:
            self._snippets_left = max(0, self._snippets_left - 1)
            return self._snippet(bpm)
        track = self._selector.next_track(bpm)
        if track is None:
            return None
        self._snippets_left = random.randint(*self._burst_snippets)
        if self._track_seconds[1]:
            seconds = random.uniform(*self._track_seconds)
            return snippet(track, seconds, self._crossfade_seconds)
        return Cue(track, fade_seconds=self._crossfade_seconds)

    def _snippet(self, bpm: float | None) -> Cue | None:
        track = self._selector.snippet_track(bpm)
        if track is None:
            return None
        fades = (CUT_SECONDS, BLEND_SECONDS, self._crossfade_seconds)
        fade = random.choices(fades, weights=(2, 1, 1))[0]
        seconds = random.uniform(*self._snippet_seconds)
        cue = snippet(track, seconds, fade, self._treatment())
        if random.random() < self._layered_snippets:
            other = self._selector.layer_track(track.beats.bpm if track.beats else None)
            if other:
                # Longer, so as to last whatever happens to the tempo of either.
                layer = snippet(other, seconds * 1.2 + 3, fade, self._treatment())
                cue = replace(cue, layer=layer)
        return cue

    def _treatment(self) -> Treatment | None:
        if random.random() < self._treated_snippets:
            return random.choice(list(Treatment))
        return None
