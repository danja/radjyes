"""Finds a track's tempo and where its beats fall.

It looks for one steady tempo throughout, which suits sequenced music and makes
mixing simple. Tracks that drift, or have no clear beat, get no beats at all.
"""

from pathlib import Path

import numpy as np

from radjyes.audio import load_mono
from radjyes.models import BeatGrid

SAMPLE_RATE = 22_050
FFT_SIZE = 1024
HOP = 256
FRAME_RATE = SAMPLE_RATE / HOP

MIN_SECONDS = 10
MIN_BPM, MAX_BPM = 70, 180
USUAL_BPM = 120
KICK_HZ = 150
KICK_WEIGHT = 4
DIVISIONS = (1, 2, 4)  # beats, eighths and sixteenths
# How much of the sound must keep to the tempo, from 0 to 1. Sequenced tracks on the
# channel score from 0.16 up, and ones played freely by hand below 0.1.
MIN_CONFIDENCE = 0.15


def find_beats(path: Path) -> BeatGrid | None:
    """None if the track is too short or has no steady beat."""
    return beats_in(load_mono(path, SAMPLE_RATE))


def beats_in(samples: np.ndarray) -> BeatGrid | None:
    if len(samples) < MIN_SECONDS * SAMPLE_RATE:
        return None
    kicks, others = _onsets(samples)
    onsets = kicks + others
    if not onsets.any():
        return None
    # The rough tempo can be mistaken for one that fits every second or third beat.
    rough = _rough_bpm(onsets)
    candidates = [rough * ratio for ratio in (1, 3 / 2, 2 / 3, 4 / 3, 3 / 4)]
    bpm, confidence = max(
        _exact_bpms(onsets, [bpm for bpm in candidates if MIN_BPM <= bpm <= MAX_BPM]),
        key=lambda found: found[1],
    )
    if confidence < MIN_CONFIDENCE:
        return None
    # Frames are timed from their starts, but respond to what is in their middles.
    # Kicks count for more here, or loud off-beat hi-hats could pass for the beat.
    first = _phase(KICK_WEIGHT * kicks + others, 60 / bpm) + FFT_SIZE / 2 / SAMPLE_RATE
    return BeatGrid(bpm, first % (60 / bpm))


def match_rate(bpm: float, target: float, max_change: float) -> float | None:
    """How much to speed up by for beats to fall in with the target tempo.

    Half or double the target does as well. None if it needs too big a change.
    """
    rate = min((target * n / bpm for n in (1, 2, 0.5)), key=lambda r: abs(np.log(r)))
    return rate if abs(rate - 1) <= max_change else None


def _onsets(samples: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """How much louder each moment is than the one before.

    The first result is for the kick drum range and the second for all the rest.
    Each adds up to 1, so that by default they count equally.
    """
    count = (len(samples) - FFT_SIZE) // HOP
    window = np.hanning(FFT_SIZE).astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(samples, FFT_SIZE)[::HOP]
    kick = max(2, round(KICK_HZ * FFT_SIZE / SAMPLE_RATE)) + 1
    low, high = np.zeros(count), np.zeros(count)
    last = None
    for start in range(0, count, 4096):  # in parts, as long tracks would fill memory
        part = frames[start : min(start + 4096, count)]
        level = np.log1p(100 * np.abs(np.fft.rfft(part * window, axis=1)))
        rise = np.maximum(np.diff(level, axis=0, prepend=level[:1] if last is None else last), 0)
        last = level[-1:]
        low[start : start + len(part)] = rise[:, 1:kick].mean(axis=1)
        high[start : start + len(part)] = rise[:, kick:].mean(axis=1)
    return _stand_out(low), _stand_out(high)


def _stand_out(rise: np.ndarray) -> np.ndarray:
    """Judge onsets against their surroundings, so loud passages don't dominate."""
    width = int(FRAME_RATE)
    onsets = np.maximum(rise - np.convolve(rise, np.ones(width) / width, mode="same"), 0)
    total = onsets.sum()
    return onsets / total if total > 0 else onsets


def _rough_bpm(onsets: np.ndarray) -> float:
    """The tempo whose beat, and multiples of it, best match the onsets."""
    size = 2 ** int(np.ceil(np.log2(2 * len(onsets))))
    correlation = np.fft.irfft(np.abs(np.fft.rfft(onsets - onsets.mean(), size)) ** 2)
    bpms = np.geomspace(MIN_BPM, MAX_BPM, 400)
    lags = 60 * FRAME_RATE / bpms
    frames = np.arange(len(correlation))
    score = sum(np.interp(lags * n, frames, correlation) for n in (1, 2, 4))
    preference = np.exp(-0.5 * (np.log2(bpms / USUAL_BPM) / 0.9) ** 2)
    return float(bpms[(score * preference).argmax()])


def _exact_bpms(onsets: np.ndarray, rough: list[float]) -> list[tuple[float, float]]:
    """Refine some tempos using the whole track at once, and say how well each fits.

    The strength of a frequency in the onsets shows how well they line up at that
    rate from start to end, so a slightly wrong tempo scores much lower.
    """
    # Fine enough to put the last beat out by only a small part of a sixteenth. One
    # transform has all the answers, and its size only grows as fast as the track.
    size = 2 ** int(np.ceil(np.log2(40 * len(onsets))))
    strengths = np.abs(np.fft.rfft(onsets, size))
    step = 60 * FRAME_RATE / size  # in bpm
    found = []
    for bpm in rough:
        steps = np.arange(int(bpm * 0.97 / step), int(bpm * 1.03 / step) + 1)
        at_divisions = [strengths[steps * n] for n in DIVISIONS]
        best = int(np.sum(at_divisions, axis=0).argmax())
        confidence = max(strength[best] for strength in at_divisions) / onsets.sum()
        found.append((float(steps[best] * step), float(confidence)))
    return found


def _phase(onsets: np.ndarray, period: float) -> float:
    """When in each beat the onsets are strongest, in seconds."""
    bins = 96
    position = np.arange(len(onsets)) / FRAME_RATE / period % 1
    folded = np.bincount((position * bins).astype(int) % bins, onsets, bins)
    near = np.arange(-4, 5)  # bins either side: about 20 ms each way
    smooth = sum(np.roll(folded, -n) for n in near)
    peak = int(smooth.argmax())
    weights = folded[(peak + near) % bins]
    return float((peak + 0.5 + near @ weights / weights.sum()) / bins * period)
