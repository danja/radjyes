"""Turns a succession of cues into one continuous flow of PCM.

A mixer pulls cues when it wants them, and owns how they are joined.
"""

import logging
import math
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from radjyes.audio import (
    BLOCK_BYTES,
    BYTES_PER_FRAME,
    BYTES_PER_SECOND,
    CHANNELS,
    SAMPLE_RATE,
    decode,
    silence,
)
from radjyes.beats import MIN_BPM, match_rate
from radjyes.cues import Cue
from radjyes.loudness import gain_to_reach
from radjyes.models import BeatGrid, Track
from radjyes.tempo import TempoCurve
from radjyes.transitions import DEFAULT_BEAT, Transition, plain, soft_clip

log = logging.getLogger(__name__)

EASE_SECONDS = 20
LONGEST_BEAT = 60 / MIN_BPM
# Too small a difference to hear the beats part during a crossfade.
NEGLIGIBLE_CHANGE = 0.0005
# Two at once are louder than one, so each is turned down.
LAYER_DB = -3

# Given the tempo now playing, if there is one, so that the choice can suit it.
NextCue = Callable[[float | None], Cue | None]


@dataclass(frozen=True)
class Block:
    """Some PCM, and the track to announce while it plays."""

    pcm: bytes
    track: Track | None
    start: float = 0  # where in the track the piece that this belongs to began


class Mixer(Protocol):
    def mix(self, next_cue: NextCue) -> Iterator[Block]:
        """Yield audio for ever. Yield silence if there is nothing to play."""


class DjMixer:
    """Fades each track into the next, with their beats together where possible.

    The incoming track is played at the outgoing one's tempo, if it has a steady
    beat and that takes no more than the permitted change. Once it has the floor to
    itself it eases back to its own tempo, if it is on for long enough. Tracks that
    can't be matched are simply crossfaded.
    """

    def __init__(
        self,
        longest_fade: float,
        max_tempo_change: float = 0,
        target_lufs: float | None = None,
    ):
        """
        longest_fade: the longest that any cue will ask for, in seconds.
        max_tempo_change: 0.06 allows 6% either way. 0 turns beat matching off.
        target_lufs: how loud to make every track. None leaves them as they are.
        """
        # Room for the fade, and for it to start up to a beat early.
        self._hold_bytes = int((longest_fade + LONGEST_BEAT) * SAMPLE_RATE) * BYTES_PER_FRAME
        self._max_tempo_change = max_tempo_change
        self._target_lufs = target_lufs

    def mix(self, next_cue: NextCue) -> Iterator[Block]:
        last: _Deck | None = None
        # The end of the last track, held back until there is one to fade it into.
        tail = b""
        ringing = _Ringing()
        while True:
            bpm = last.beats_out.bpm if last and last.beats_out else None
            cue = next_cue(bpm)
            deck = self._load_layers(cue, bpm) if cue else None
            head = deck.read_head() if deck else b""
            if not head:
                yield from _blocks(ringing.over(tail), last)
                yield Block(ringing.over(silence(1)), None)
                tail, last = b"", None
                continue

            fade = min(len(tail), len(head), deck.fade_bytes)
            start = len(tail) - fade
            if deck.matched:
                # Anything left of the last track after this is dropped.
                start = _align(start, tail, last, deck)
            joined, rest = join(
                tail[: start + fade], head[:fade], cue.transition, _beat_seconds(last, deck)
            )
            joined = ringing.over(joined)
            ringing.add(rest)
            middle = start + fade // BYTES_PER_FRAME // 2 * BYTES_PER_FRAME
            yield from _blocks(joined[:middle], last)
            yield from _blocks(joined[middle:], deck)

            held = bytearray(head[fade:])
            while pcm := deck.read():
                held += pcm
                ready = len(held) - self._hold_bytes
                if ready > 0:
                    yield from _blocks(ringing.over(bytes(held[:ready])), deck)
                    del held[:ready]
            tail, last = bytes(held), deck

    def _load_layers(self, cue: Cue, bpm: float | None) -> "_Deck":
        if cue.layer is None:
            return self._load(cue, bpm)
        deck = self._load(cue, bpm, layered=True)
        # Pieces start on a beat, so at the same tempo the beats stay together.
        layer = self._load(cue.layer, deck.beats_in and deck.beats_in.bpm, layered=True)
        deck.pcm = overlay(deck.pcm, layer.pcm)
        return deck

    def _load(self, cue: Cue, bpm: float | None, layered: bool = False) -> "_Deck":
        track = cue.track
        # The treatment may leave no beat to speak of.
        beats = track.beats
        if cue.treatment and not cue.treatment.keeps_beat:
            beats = None
        rate = None
        if bpm and beats and self._max_tempo_change:
            rate = match_rate(beats.bpm, bpm, self._max_tempo_change)
        matched = rate is not None
        if rate is None or abs(rate - 1) < NEGLIGIBLE_CHANGE:
            rate = 1

        length = cue.seconds
        if length is None and track.duration is not None:
            length = track.duration - cue.start
        # A short track needs room to fade in before it starts to fade out.
        fade = cue.fade_seconds
        if length is not None:
            speed = rate * (cue.treatment.speed if cue.treatment else 1)
            fade = min(fade, length / speed / 2)

        tempo = TempoCurve.steady(rate)
        eased = fade * rate + EASE_SECONDS  # in the track's own time
        # Layers stay together by staying at one tempo.
        long_enough = length is not None and length >= eased + fade
        if rate != 1 and long_enough and not layered:
            tempo = TempoCurve.easing(rate, fade * rate, EASE_SECONDS)

        beats_in = beats_out = None
        if beats:
            first = (beats.first - cue.start) % beats.period
            beats_in = BeatGrid(beats.bpm * rate, tempo.heard_at(first))
            # Any beat from after the tempo has settled places all the later ones.
            settled = first + math.ceil(eased / beats.period) * beats.period
            beats_out = BeatGrid(beats.bpm * tempo.last_rate, tempo.heard_at(settled))
        if matched:
            log.info("beat matching %s at %.1f bpm (x%.3f)", track.title, beats_in.bpm, rate)
        gain = 0.0
        if track.loudness and self._target_lufs is not None:
            gain = gain_to_reach(self._target_lufs, track.loudness)
        if layered:
            gain += LAYER_DB
        effects = []
        if cue.treatment:
            log.info("%s %s", track.title, cue.treatment.value)
            effects = cue.treatment.filters(beats_in and beats_in.period)
        return _Deck(
            track,
            decode(track.path, cue.start, cue.seconds, tempo, gain, effects),
            int(fade * SAMPLE_RATE) * BYTES_PER_FRAME,
            beats_in,
            beats_out,
            matched,
            cue.start,
        )


@dataclass
class _Deck:
    """A track being played. Beats are as heard, after any change of tempo."""

    track: Track
    pcm: Iterator[bytes]
    fade_bytes: int
    beats_in: BeatGrid | None  # while fading in
    beats_out: BeatGrid | None  # while fading out
    matched: bool  # its tempo fits the track before
    start: float  # in the track's own time
    bytes_read: int = 0

    def read(self) -> bytes:
        pcm = next(self.pcm, b"")
        self.bytes_read += len(pcm)
        return pcm

    def read_head(self) -> bytes:
        """Enough to fade in with, and something in any case if there is any audio."""
        head = b""
        while len(head) < max(self.fade_bytes, 1) and (pcm := self.read()):
            head += pcm
        return head


def _align(latest: int, tail: bytes, outgoing: _Deck, incoming: _Deck) -> int:
    """The last place in the tail, up to `latest`, where the beats come together."""
    tail_time = (outgoing.bytes_read - len(tail)) / BYTES_PER_SECOND
    meeting = outgoing.beats_out.first - tail_time - incoming.beats_in.first
    period = min(outgoing.beats_out.period, incoming.beats_in.period)
    early = (latest / BYTES_PER_SECOND - meeting) % period
    aligned = latest - round(early * SAMPLE_RATE) * BYTES_PER_FRAME
    return aligned if aligned >= 0 else latest


def overlay(under: Iterator[bytes], over: Iterator[bytes]) -> Iterator[bytes]:
    """Play two pieces at once, for as long as the first lasts."""
    with closing(under), closing(over):
        for pcm in under:
            mixed = np.frombuffer(pcm, dtype="<f4").copy()
            other = np.frombuffer(next(over, b""), dtype="<f4")[: len(mixed)]
            mixed[: len(other)] += other
            yield mixed.clip(-1, 1).tobytes()


class _Ringing:
    """What is left of a transition's echoes, to go over whatever plays next."""

    def __init__(self):
        self._left = _samples(b"")

    def add(self, sound: np.ndarray) -> None:
        longer, shorter = sorted((self._left, sound), key=len, reverse=True)
        self._left = longer.copy()
        self._left[: len(shorter)] += shorter

    def over(self, pcm: bytes) -> bytes:
        if not len(self._left):
            return pcm
        mixed = _samples(pcm).copy()
        now = self._left[: len(mixed)]
        mixed[: len(now)] += now
        self._left = self._left[len(now) :]
        return soft_clip(mixed).tobytes()


def _beat_seconds(outgoing: _Deck | None, incoming: _Deck) -> float:
    for beats in (outgoing and outgoing.beats_out, incoming.beats_in):
        if beats:
            return beats.period
    return DEFAULT_BEAT


def join(
    outgoing: bytes, incoming: bytes, transition: Transition | None = None,
    beat: float = DEFAULT_BEAT,
) -> tuple[bytes, np.ndarray]:
    """Bring in one piece over the end of another.

    Returns that, and anything that the transition has left to ring on afterwards.
    """
    a, b = _samples(outgoing), _samples(incoming)
    if transition and len(a) and len(b):
        log.info("transition: %s", transition.value)
        a, b = transition.apply(a, b, beat)
    else:
        a, b = plain(a, b)
    length = len(outgoing) // BYTES_PER_FRAME
    joined, rest = a[:length].copy(), a[length:]
    joined[length - len(b) :] += b
    if transition:
        joined = soft_clip(joined)
    return joined.astype("<f4").tobytes(), rest


def _samples(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm, dtype="<f4").reshape(-1, CHANNELS)


def _blocks(pcm: bytes, deck: _Deck | None) -> Iterator[Block]:
    """Small pieces, to keep the flow to listeners steady."""
    for start in range(0, len(pcm), BLOCK_BYTES):
        block = pcm[start : start + BLOCK_BYTES]
        yield Block(block, deck.track, deck.start) if deck else Block(block, None)
