import wave
from dataclasses import replace

import numpy as np
import pytest

from radjyes.audio import SAMPLE_RATE, decode
from radjyes.cues import snippet
from radjyes.mixer import DjMixer, overlay
from radjyes.models import BeatGrid, Track, Video
from radjyes.programme import Programme
from radjyes.selector import RandomSelector
from radjyes.treatments import Treatment


@pytest.fixture
def clicks(tmp_path):
    """Makes a track of clicks on the beat, the first of them after one beat."""

    def make(name, bpm, seconds=10.0):
        samples = np.zeros(int(seconds * SAMPLE_RATE))
        for time in np.arange(60 / bpm, seconds, 60 / bpm):
            samples[round(time * SAMPLE_RATE) :][:48] = 0.5
        path = tmp_path / f"{name}.wav"
        with wave.open(str(path), "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(SAMPLE_RATE)
            f.writeframes((samples * 32767).astype("<i2").tobytes())
        return Track(name, name, path, seconds, BeatGrid(bpm, 60 / bpm))

    return make


def heard(pcm):
    return np.frombuffer(pcm, "<f4").reshape(-1, 2).mean(axis=1)


def treated(track, treatment, beat_seconds=None, **section):
    return heard(b"".join(decode(track.path, **section, effects=treatment.filters(beat_seconds))))


def click_times(samples, level=0.05):
    loud = np.flatnonzero(np.abs(samples) > level) / SAMPLE_RATE
    return loud[np.insert(np.diff(loud) > 0.05, 0, True)]


def play(cue, **options):
    """What one cue sounds like, with nothing before or after it."""
    cues = iter([cue])
    blocks = DjMixer(0, **options).mix(lambda bpm: next(cues, None))
    pcm = b""
    for block in blocks:
        if block.track is None:
            break
        pcm += block.pcm
    return heard(pcm)


def test_reversed(clicks):
    samples = treated(clicks("a", 60, 3.2), Treatment.REVERSED)
    assert click_times(samples) == pytest.approx([0.2, 1.2, 2.2], abs=0.005)


def test_half_speed(clicks):
    samples = treated(clicks("a", 60, 3.2), Treatment.HALF_SPEED)
    assert len(samples) / SAMPLE_RATE == pytest.approx(6.4, abs=0.01)
    assert click_times(samples) == pytest.approx([2, 4, 6], abs=0.005)


def test_stutter_repeats_the_opening_and_stays_on_the_beat(clicks):
    samples = treated(clicks("a", 120), Treatment.STUTTER, 0.5, start=0.47, seconds=1.5)
    # Five half beats, each opening with the click, and then on with the rest.
    expected = [0.03, 0.28, 0.53, 0.78, 1.03, 1.53, 2.03]
    assert click_times(samples) == pytest.approx(expected, abs=0.005)


def test_echo_falls_between_the_beats(clicks):
    samples = treated(clicks("a", 120), Treatment.ECHO, 0.5, start=0.47, seconds=0.4)
    assert click_times(samples) == pytest.approx([0.03, 0.405, 0.78], abs=0.005)


@pytest.mark.parametrize("treatment", [None, *Treatment])
def test_treated_snippets_last_as_long_as_asked(clicks, treatment):
    cue = snippet(clicks("a", 120, 20), 4, 0.5, treatment)
    extra = 1 if treatment is Treatment.STUTTER else 0  # two beats
    echo = 0.75 if treatment is Treatment.ECHO else 0
    assert len(play(cue)) / SAMPLE_RATE == pytest.approx(4.5 + extra + echo, abs=0.05)


@pytest.mark.parametrize("treatment", [None, Treatment.STUTTER])
def test_layers_keep_their_beats_together(clicks, treatment):
    for _ in range(3):
        under = snippet(clicks("a", 120, 20), 6, 0, treatment)
        over = snippet(clicks("b", 124, 20), 10, 0)
        layered = replace(under, layer=over)
        alone = play(under, max_tempo_change=0.06)
        both = play(layered, max_tempo_change=0.06)
        assert len(both) == len(alone)
        times = click_times(both)
        # Every click of either falls on one grid. The stutter has some on half beats.
        period = 0.25 if treatment else 0.5
        assert (times - times[0] + 0.1) % period == pytest.approx(0.1, abs=0.02)
        assert np.square(both).sum() > 0.7 * np.square(alone).sum()


def test_overlay_lasts_as_long_as_the_first():
    a, b = (np.full(8, level, "<f4").tobytes() for level in (0.25, 0.5))
    short_over = b"".join(overlay((x for x in [a, a, a]), (x for x in [b])))
    assert np.frombuffer(short_over, "<f4").tolist() == [0.75] * 8 + [0.25] * 16
    long_over = b"".join(overlay((x for x in [a]), (x for x in [b, b])))
    assert np.frombuffer(long_over, "<f4").tolist() == [0.75] * 8


def test_programme_treats_and_layers_some_snippets(library, make_tone):
    for id in "abcd":
        library.add(Video(id, id), make_tone(f"{id}.wav", 3), 3)
    options = {"whole_tracks": False, "snippet_seconds": (0.5, 1)}
    some = Programme(
        RandomSelector(library), 0.2, treated_snippets=0.5, layered_snippets=0.5, **options
    )
    cues = [some.next_cue() for _ in range(80)]
    assert {cue.treatment for cue in cues} == {None, *Treatment}
    layered = [cue for cue in cues if cue.layer]
    assert 20 < len(layered) < 60
    assert all(cue.layer.track != cue.track for cue in layered)
    plain = Programme(RandomSelector(library), 0.2, **options)
    assert not any(c.treatment or c.layer for c in (plain.next_cue() for _ in range(20)))


def test_nothing_is_layered_on_the_only_track(library, make_tone):
    library.add(Video("a", "a"), make_tone("a.wav", 3), 3)
    only = Programme(
        RandomSelector(library), 0.2, whole_tracks=False, snippet_seconds=(0.5, 1),
        layered_snippets=1,
    )
    assert only.next_cue().layer is None
