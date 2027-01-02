"""Decides what the station plays: pieces of tracks, of all sorts of lengths."""

import random
from dataclasses import replace

from radjyes.cues import Cue, piece
from radjyes.selector import RandomSelector
from radjyes.transitions import Transition
from radjyes.treatments import Treatment

CUT_SECONDS = 0.02  # just enough not to click
BLEND_SECONDS = 0.5
EFFECT_SECONDS = (4, 8)  # for the effects that have both tracks playing
# How much to favour short pieces. Near 0, there are as many from 5 to 10 seconds as from
# 50 to 100. At 1, there are ten times as many.
LENGTH_SKEW = 0.25
# Longer pieces are played as they are, without treatments or layers.
LONGEST_ALTERED = 30  # seconds
TRANSITION_WEIGHTS = {Transition.DUB_ECHO: 2, Transition.FILTER: 2}  # 1 for the others


class Programme:
    def __init__(
        self,
        selector: RandomSelector,
        crossfade_seconds: float,
        piece_seconds: tuple[float, float],
        treated_pieces: float = 0,
        layered_pieces: float = 0,
        transition_effects: float = 0,
    ):
        """
        piece_seconds: shortest and longest.
        treated_pieces: how many to reverse, slow down and so on, from 0 to 1.
        layered_pieces: how many to play another on top of, from 0 to 1.
        transition_effects: how many transitions to use an effect for, from 0 to 1.
        """
        self._selector = selector
        self._crossfade_seconds = crossfade_seconds
        self._piece_seconds = piece_seconds
        self._treated_pieces = treated_pieces
        self._layered_pieces = layered_pieces
        self._transition_effects = transition_effects
        self._last_effect: Transition | None = None  # so as not to repeat it

    def next_cue(self, bpm: float | None = None) -> Cue | None:
        """bpm: the tempo now playing, if it has one."""
        track = self._selector.next_track(bpm)
        if track is None:
            return None
        seconds = self._length()
        transition, fade = self._way_in()
        if seconds > LONGEST_ALTERED:
            return replace(piece(track, seconds, fade), transition=transition)
        cue = piece(track, seconds, fade, self._treatment())
        if random.random() < self._layered_pieces:
            other = self._selector.layer_track(track.beats.bpm if track.beats else None)
            if other:
                # Longer, so as to last whatever happens to the tempo of either.
                layer = piece(other, seconds * 1.2 + 3, fade, self._treatment())
                cue = replace(cue, layer=layer)
        return replace(cue, transition=transition)

    def _way_in(self) -> tuple[Transition | None, float]:
        """An effect, or None for a plain cut or fade, and how long to overlap for."""
        if random.random() >= self._transition_effects:
            fades = (CUT_SECONDS, BLEND_SECONDS, self._crossfade_seconds)
            return None, random.choices(fades, weights=(2, 1, 1))[0]
        kinds = [kind for kind in Transition if kind != self._last_effect]
        weights = [TRANSITION_WEIGHTS.get(kind, 1) for kind in kinds]
        kind = self._last_effect = random.choices(kinds, weights)[0]
        return kind, random.uniform(*EFFECT_SECONDS) if kind.blends else CUT_SECONDS

    def _length(self) -> float:
        """Any length, but the longer the rarer, or they would take up most of the time."""
        shortest, longest = (seconds**-LENGTH_SKEW for seconds in self._piece_seconds)
        return random.uniform(longest, shortest) ** (-1 / LENGTH_SKEW)

    def _treatment(self) -> Treatment | None:
        if random.random() < self._treated_pieces:
            return random.choice(list(Treatment))
        return None
