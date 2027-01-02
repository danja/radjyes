import tracemalloc
import wave

import numpy as np
import pytest

from radjyes.audio import BYTES_PER_SECOND, load_mono
from radjyes.beats import SAMPLE_RATE, beats_in, find_beats, match_rate
from radjyes.cues import Cue
from radjyes.library import Library
from radjyes.mixer import DjMixer
from radjyes.models import Analysis, BeatGrid, Track, Video
from radjyes.selector import RandomSelector


def drum_loop(bpm, first, seconds=30):
    """Kicks on the beat, hi-hats between, and a snare on every other beat."""
    rng = np.random.default_rng(0)
    samples = rng.normal(0, 0.003, int(SAMPLE_RATE * seconds))
    t = np.arange(SAMPLE_RATE // 8) / SAMPLE_RATE
    kick = np.sin(2 * np.pi * 55 * t) * np.exp(-25 * t)
    hat = np.diff(rng.normal(0, 0.15, len(t) + 1)) * np.exp(-80 * t)  # no low end
    for beat, time in enumerate(np.arange(first, seconds - 1, 60 / bpm)):
        at, between = (int(x * SAMPLE_RATE) for x in (time, time + 30 / bpm))
        samples[at : at + len(t)] += kick + hat * 1.5 * (beat % 2)
        samples[between : between + len(t)] += hat
    return samples.astype("<f4")


def mix(next_cue):
    """What the mixer plays until it runs out of tracks, as mono samples."""
    pcm = b""
    for block in DjMixer(4, max_tempo_change=0.06).mix(next_cue):
        if block.track is None:
            break
        pcm += block.pcm
    mono = np.frombuffer(pcm, "<f4").reshape(-1, 2).mean(axis=1)
    times = np.arange(0, len(mono), 48_000 / SAMPLE_RATE)
    return np.interp(times, np.arange(len(mono)), mono).astype("<f4")


def gap_between_beats(mono, before, after, bpm):
    """How far the beats in one stretch of time are from where another puts them."""
    grids = [beats_in(mono[a * SAMPLE_RATE : b * SAMPLE_RATE]) for a, b in (before, after)]
    for grid in grids:
        assert grid.bpm == pytest.approx(bpm, abs=0.2)
    # Measured between the two, as tiny errors in the tempo add up further away.
    middle = (before[1] + after[0]) / 2
    times = []
    for grid, (start, _) in zip(grids, (before, after)):
        first = start + grid.first
        times.append(first + round((middle - first) / grid.period) * grid.period)
    return distance(*times, 60 / bpm)


def distance(a, b, period):
    return abs((a - b + period / 2) % period - period / 2)


@pytest.fixture
def drum_track(tmp_path):
    def make(name, bpm, first, seconds=30):
        path = tmp_path / f"{name}.wav"
        with wave.open(str(path), "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(SAMPLE_RATE)
            pcm = drum_loop(bpm, first, seconds) * 0.4
            f.writeframes((pcm.clip(-1, 1) * 32767).astype("<i2").tobytes())
        return Track(name, name, path, seconds, find_beats(path))

    return make


@pytest.mark.parametrize("bpm", [83, 97.3, 120, 128, 140.5, 174])
def test_finds_tempo_and_beats(bpm):
    grid = beats_in(drum_loop(bpm, 0.2))
    assert match_rate(grid.bpm, bpm, 0.001)  # the same, or half or double
    assert distance(grid.first, 0.2, grid.period) < 0.02


def test_long_tracks_need_little_memory():
    rng = np.random.default_rng(0)
    long = np.tile(drum_loop(120, 0.5, 61)[: 60 * SAMPLE_RATE], 40)
    long += rng.normal(0, 0.003, len(long)).astype("<f4")
    tracemalloc.start()
    try:
        found = beats_in(long)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert found.bpm == pytest.approx(120, abs=0.01)
    assert peak < 1e9


def test_noise_silence_and_scraps_have_no_beat():
    noise = np.random.default_rng(0).normal(0, 0.1, SAMPLE_RATE * 30).astype("<f4")
    assert beats_in(noise) is None
    assert beats_in(np.zeros(SAMPLE_RATE * 30, "<f4")) is None
    assert beats_in(drum_loop(120, 0)[:SAMPLE_RATE]) is None
    assert beats_in(np.zeros(0, "<f4")) is None


def test_match_rate():
    assert match_rate(120, 126, 0.06) == pytest.approx(1.05)
    assert match_rate(70, 140, 0.06) == 1
    assert match_rate(168, 86, 0.06) == pytest.approx(1.0238, abs=1e-4)
    assert match_rate(100, 130, 0.06) is None


@pytest.mark.parametrize(("bpm", "first"), [(120, 0.31), (114, 0.1), (125, 0.44)])
def test_short_tracks_keep_the_same_beat_throughout(drum_track, bpm, first):
    fade = 4
    # Too short to ease back to their own tempo.
    a, b = drum_track("a", 120, 0.15, 27), drum_track("b", bpm, first, 27)
    queue = iter([a, b, None])
    asked = []

    def next_cue(bpm):
        asked.append(bpm)
        track = next(queue)
        return track and Cue(track, fade_seconds=fade)

    mono = mix(next_cue)
    assert asked == [None, pytest.approx(120, abs=0.05), pytest.approx(120, abs=0.05)]
    assert gap_between_beats(mono, (0, 22), (28, 48), 120) < 0.02


def test_cuts_land_on_the_beat(drum_track):
    a, b = drum_track("a", 120, 0.15, 20), drum_track("b", 125, 0.44, 20)
    queue = iter([Cue(a), Cue(b, start=3.3, seconds=16, fade_seconds=0.02), None])
    mono = mix(lambda bpm: next(queue))
    assert gap_between_beats(mono, (0, 18), (21, 34), 120) < 0.02


def test_tempo_eases_back_and_the_next_track_still_matches(drum_track):
    a = drum_track("a", 120, 0.15, 20)
    b = drum_track("b", 126, 0.31, 60)
    c = drum_track("c", 130, 0.2, 27)
    queue = iter([a, b, c, None])
    asked = []
    fade = 4

    def next_cue(bpm):
        asked.append(bpm)
        track = next(queue)
        return track and Cue(track, fade_seconds=fade)

    mono = mix(next_cue)
    assert asked == [None] + [pytest.approx(bpm, abs=0.05) for bpm in (120, 126, 126)]
    # a runs to 20 with b joining at 16. b is easing from 20 to 41, and c joins at 73.
    assert beats_in(mono[: 15 * SAMPLE_RATE]).bpm == pytest.approx(120, abs=0.2)
    assert gap_between_beats(mono, (45, 70), (78, 96), 126) < 0.02


def test_tempo_is_left_alone_when_too_different(drum_track):
    a, b = drum_track("a", 120, 0.15, 12), drum_track("b", 100, 0.1, 12)
    queue = iter([Cue(a, fade_seconds=2), Cue(b, fade_seconds=2), None])
    seconds = 0
    for block in DjMixer(2, max_tempo_change=0.06).mix(lambda bpm: next(queue)):
        if block.track is None:
            break
        seconds += len(block.pcm) / BYTES_PER_SECOND
    assert seconds == pytest.approx(12 + 12 - 2, abs=0.05)


def test_selector_leans_towards_matching_tempos(library, make_tone):
    for n in range(20):
        track = library.add(Video(str(n), str(n)), make_tone(f"{n}.opus"), 0.5)
        library.set_analysis(track, Analysis(BeatGrid(120 if n % 2 else 97, 0)))
    selector = RandomSelector(library, max_tempo_change=0.06)
    played = [selector.next_track(120) for _ in range(600)]
    matching = sum(track.beats.bpm == 120 for track in played) / len(played)
    assert 0.65 < matching < 0.9
    # The rest must still get their turn.
    assert len({track.id for track in played}) == 20
