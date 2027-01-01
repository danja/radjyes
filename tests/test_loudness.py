import subprocess

import numpy as np
import pytest

from radjyes.audio import decode
from radjyes.cues import Cue
from radjyes.loudness import gain_to_reach, measure_loudness
from radjyes.mixer import DjMixer
from radjyes.models import Loudness, Track


@pytest.fixture
def noise(tmp_path):
    def make(name, level):
        path = tmp_path / f"{name}.wav"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi",
             "-i", f"anoisesrc=color=pink:duration=8:seed=1:amplitude={level}", str(path)],
            check=True,
        )
        return Track(name, name, path, 8, loudness=measure_loudness(path))

    return make


def test_gain():
    assert gain_to_reach(-18, Loudness(-10, 0)) == -8
    assert gain_to_reach(-18, Loudness(-24, -8)) == 6
    assert gain_to_reach(-18, Loudness(-40, -10)) == 15  # held back by its peaks


def test_silence_and_junk_have_no_loudness(tmp_path):
    junk, silence = tmp_path / "junk.wav", tmp_path / "silence.wav"
    junk.write_text("not audio")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=duration=2", str(silence)],
        check=True,
    )
    assert measure_loudness(junk) is None
    assert measure_loudness(silence) is None


def test_mixer_evens_out_loudness(noise):
    loud, quiet = noise("loud", 0.9), noise("quiet", 0.05)
    assert loud.loudness.lufs - quiet.loudness.lufs > 20
    levels = {}
    for target in (None, -20):
        queue = iter([Cue(loud), Cue(quiet), None])
        parts = {"loud": [], "quiet": []}
        for block in DjMixer(0, target_lufs=target).mix(lambda bpm: next(queue)):
            if block.track is None:
                break
            parts[block.track.id].append(np.frombuffer(block.pcm, "<f4"))
        rms = {k: np.sqrt(np.mean(np.concatenate(v) ** 2)) for k, v in parts.items()}
        levels[target] = 20 * np.log10(rms["loud"] / rms["quiet"])
    assert levels[None] > 20
    assert abs(levels[-20]) < 1


def test_turning_up_limits_peaks_and_keeps_time(noise):
    track = noise("n", 0.5)
    plain = np.frombuffer(b"".join(decode(track.path)), "<f4")
    louder = np.frombuffer(b"".join(decode(track.path, gain_db=12)), "<f4")
    assert np.abs(plain).max() * 4 > 1
    assert np.abs(louder).max() <= 0.9
    assert len(louder) == len(plain)
    lag = np.correlate(louder[2000:40000], plain[1000:41000], "valid").argmax() - 1000
    assert abs(lag) <= 2
