import itertools
import random

import numpy as np
import pytest

from radjyes.audio import BYTES_PER_SECOND, SAMPLE_RATE
from radjyes.cues import Cue
from radjyes.mixer import DjMixer, join
from radjyes.models import Track, Video
from radjyes.programme import CUT_SECONDS, EFFECT_SECONDS, Programme
from radjyes.selector import RandomSelector
from radjyes.transitions import Transition, soft_clip

BEAT = 0.5


@pytest.fixture(autouse=True)
def seed():
    random.seed(1)


def noise(seconds, level=0.1, seed=0):
    rng = np.random.default_rng(seed)
    return rng.normal(0, level, (round(seconds * SAMPLE_RATE), 2)).astype(np.float32)


def tone(hz, seconds):
    wave = 0.3 * np.sin(2 * np.pi * hz * np.arange(round(seconds * SAMPLE_RATE)) / SAMPLE_RATE)
    return np.stack([wave, wave], axis=1).astype(np.float32)


def clicks(times, seconds):
    samples = np.zeros((round(seconds * SAMPLE_RATE), 2), np.float32)
    for time in times:
        samples[round(time * SAMPLE_RATE) :][:48] = 0.5
    return samples


def click_times(samples, level):
    loud = np.flatnonzero(np.abs(samples).max(axis=1) > level) / SAMPLE_RATE
    return loud[np.insert(np.diff(loud) > 0.05, 0, True)]


def part(samples, start, end):
    return samples[round(start * SAMPLE_RATE) : round(end * SAMPLE_RATE)]


def power(samples, low=0, high=24_000):
    spectrum = np.abs(np.fft.rfft(samples[:, 0])) ** 2
    hz = np.fft.rfftfreq(len(samples), 1 / SAMPLE_RATE)
    return spectrum[(hz >= low) & (hz < high)].sum() / len(samples) ** 2


def pitch(samples):
    return np.abs(np.fft.rfft(samples[:, 0], SAMPLE_RATE)).argmax()


@pytest.mark.parametrize("kind", Transition)
@pytest.mark.parametrize("beat", [0.34, 0.5, 0.86])
@pytest.mark.parametrize("before", [0.02, 0.3, 4.8])
def test_all_fit_in_and_die_away(kind, beat, before):
    fade = 4 if kind.blends else 0.02
    out, into = noise(before + fade), noise(fade, seed=1)
    joined, rest = join(out.tobytes(), into.tobytes(), kind, beat)
    assert len(joined) == out.nbytes
    samples = np.frombuffer(joined, "<f4")
    assert np.isfinite(samples).all() and np.isfinite(rest).all()
    assert np.abs(samples).max() <= 1
    assert len(rest) < 11 * SAMPLE_RATE
    if len(rest):
        assert np.abs(rest[-SAMPLE_RATE // 20 :]).max() < 0.01
    # It ends on the untouched sound of the new one.
    _, after = kind.apply(out, into, beat)
    assert len(after) == len(into)
    assert after[-1] == pytest.approx(into[-1], abs=0.001)


def test_dub_echo_keeps_time_and_gets_quieter_and_duller():
    out = clicks([3.5], 4.02)  # half a second, a beat, before the join
    wet, _ = Transition.DUB_ECHO.apply(out, out[:960] * 0, BEAT)
    times = click_times(wet, 0.008)
    assert times[:4] == pytest.approx(3.5 + 0.375 * np.arange(4), abs=0.01)
    repeats = [part(wet, t - 0.01, t + 0.1) for t in 3.5 + 0.375 * np.arange(1, 6)]
    assert all(power(a) > power(b) for a, b in itertools.pairwise(repeats))
    brightness = [power(r, 2000) / power(r, 0, 1000) for r in repeats]
    assert all(a > b for a, b in itertools.pairwise(brightness))


def test_filter_takes_one_away_as_the_other_opens():
    seen = set()
    for _ in range(10):
        out, into = Transition.FILTER.apply(noise(6), noise(4, seed=1), BEAT)
        low, high = (power(part(out, 4, 4.5), *band) for band in ((0, 300), (4000, 24_000)))
        original = noise(6)
        low /= power(part(original, 4, 4.5), 0, 300)
        high /= power(part(original, 4, 4.5), 4000, 24_000)
        thin = low < high
        seen.add(thin)
        # The new one starts at the other end, and finishes whole.
        start = part(into, 0.3, 0.8)
        balance = power(start, 4000) / power(start, 0, 300)
        untouched = part(noise(4, seed=1), 0.3, 0.8)
        normal = power(untouched, 4000) / power(untouched, 0, 300)
        assert balance < normal / 5 if thin else balance > normal * 5
        assert part(into, 3.99, 4) == pytest.approx(part(noise(4, seed=1), 3.99, 4), abs=0.02)
    assert seen == {True, False}


def test_bass_swap_has_one_bass_at_a_time():
    out, into = Transition.BASS_SWAP.apply(tone(60, 5), tone(60, 4), BEAT)
    overlap = out[SAMPLE_RATE:]
    first, second = ((power(part(x, 0.5, 1.5)), power(part(x, 2.5, 3.5))) for x in (overlap, into))
    assert first[0] > 50 * first[1] and second[1] > 50 * second[0]


def test_tape_stop_falls_in_pitch():
    out, _ = Transition.TAPE_STOP.apply(tone(880, 4), tone(100, 0.02), BEAT)
    assert pitch(part(out, 1, 2)) == 880
    early, late = pitch(part(out, 3.05, 3.15)), pitch(part(out, 3.7, 3.8))
    assert 750 < early < 880 and 150 < late < 300


def test_backspin_goes_backwards_faster():
    rising = np.cumsum(np.linspace(200, 1000, 4 * SAMPLE_RATE)) / SAMPLE_RATE
    wave = np.stack([0.3 * np.sin(2 * np.pi * rising)] * 2, axis=1).astype(np.float32)
    out, _ = Transition.BACKSPIN.apply(wave, tone(100, 0.02), BEAT)
    spun = 4 - 0.02 - 0.75
    assert pitch(part(out, spun + 0.02, spun + 0.07)) > 2 * pitch(part(out, spun - 0.1, spun))
    assert pitch(part(out, 3.9, 3.95)) < 400


def test_loop_roll_speeds_up():
    out = clicks([2.01], 3.02)  # just after the start of the last two beats
    rolled, _ = Transition.LOOP_ROLL.apply(out, out[:960] * 0, BEAT)
    beats = [0, 0.5, 1, 1.25, 1.5, 1.625, 1.75, 1.875]
    times = click_times(rolled, 0.1)
    assert times == pytest.approx(2.01 + np.array(beats) * BEAT, abs=0.005)


def test_chop_is_one_or_the_other():
    out, into = Transition.CHOP.apply(np.ones((240_000, 2), "f4"), np.ones((192_000, 2), "f4"), BEAT)
    gates = np.stack([out[48_000:, 0], into[:, 0]])
    assert gates.sum(axis=0) == pytest.approx(1, abs=1e-5)
    middles = gates[:, 6000::12_000]  # of each half beat
    assert set(middles.round(3).flatten()) == {0, 1}
    assert middles[:, 0].tolist() == [1, 0] and middles[:, -1].tolist() == [0, 1]
    assert np.count_nonzero(np.diff(middles[1])) >= 3


def test_freeze_holds_the_last_note():
    out, _ = Transition.FREEZE.apply(tone(440, 2), tone(100, 0.02), BEAT)
    later = part(out, 3, 4)
    assert pitch(later) == pytest.approx(440, abs=12)
    assert 0.02 < np.abs(later).max() < 0.5


def test_scratch_lets_go_in_time():
    out, into = Transition.SCRATCH.apply(tone(100, 5), tone(440, 4), BEAT)
    # Let go after five beats, and then exactly where it would have been.
    assert part(into, 2.51, 4) == pytest.approx(part(tone(440, 4), 2.51, 4))
    scratching, straight = part(into, 0, 2.5), part(tone(440, 4), 0, 2.5)
    assert power(scratching) > 0.1 * power(straight)
    assert power(scratching, 430, 450) < 0.3 * power(straight, 430, 450)
    # The old one plays on underneath until then, and is gone a beat later.
    assert part(out, 0, 3.5) == pytest.approx(part(tone(100, 5), 0, 3.5))
    assert np.abs(part(out, 4.01, 5)).max() == 0


@pytest.mark.parametrize("kind", [Transition.ROLL_ECHO, Transition.STOP_ECHO, Transition.SPIN_ECHO])
def test_effects_thrown_into_the_echo_ring_on(kind):
    out, _ = kind.apply(noise(4), noise(0.02, seed=1), BEAT)
    assert 1e-9 < power(part(out, 5, 5.5)) < power(part(out, 4.1, 4.6)) < power(part(out, 2, 2.5))


def test_soft_clip_only_touches_peaks():
    samples = np.array([-3, -0.8, 0, 0.5, 0.85, 0.9, 2], np.float32)
    clipped = soft_clip(samples)
    assert clipped[1:5].tolist() == samples[1:5].tolist()
    assert np.abs(clipped).max() <= 1 and 0.85 < clipped[5] < 0.9


def test_echoes_ring_on_over_everything_after(make_tone):
    """Even over a track shorter than they are, and the silence after that."""
    a, b = (Track(id, id, make_tone(f"{id}.wav", 1), 1) for id in "ab")

    def levels(transition):
        cues = iter([Cue(a), Cue(b, fade_seconds=0.02, transition=transition)])
        mixer = DjMixer(0.5).mix(lambda bpm: next(cues, None))
        pcm = b""
        while len(pcm) < 3.5 * BYTES_PER_SECOND:
            pcm += next(mixer).pcm
        samples = np.frombuffer(pcm, "<f4").reshape(-1, 2)
        return [power(part(samples, *when)) for when in ((1.2, 1.9), (2.1, 2.9))]

    assert levels(None)[1] == 0
    assert levels(Transition.DUB_ECHO)[1] > 0
    assert levels(Transition.FREEZE)[1] > 0


def test_programme_uses_effects_for_some(library, make_tone):
    for id in "abcd":
        library.add(Video(id, id), make_tone(f"{id}.wav", 3), 3)

    def cues(share, count):
        station = Programme(RandomSelector(library), 1, (0.5, 1), transition_effects=share)
        return [station.next_cue() for _ in range(count)]

    some = cues(0.8, 200)
    assert {cue.transition for cue in some} == {None, *Transition}
    for cue in some:
        if cue.transition:
            shortest, longest = EFFECT_SECONDS if cue.transition.blends else (CUT_SECONDS,) * 2
            assert shortest <= cue.fade_seconds <= longest
    effects = [cue.transition for cue in some if cue.transition]
    assert all(a != b for a, b in itertools.pairwise(effects))
    assert not any(cue.transition for cue in cues(0, 20))
