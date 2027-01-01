"""Tells music from talk, by listening.

Uses YAMNet, a small model from Google that scores short pieces of audio for 521
kinds of sound. It is downloaded once, and kept with the station's data.
"""

import hashlib
import urllib.request
from collections.abc import Collection
from pathlib import Path

import numpy as np
from ai_edge_litert.interpreter import Interpreter

from radjyes.audio import load_mono
from radjyes.checks import Rejected
from radjyes.models import Track

MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/"
    "audio_classifier/yamnet/float32/1/yamnet.tflite"
)
MODEL_SHA256 = "4d8b4a53282dc83ef04e3e7dbc4fbc98082e34e44ed798e16c3a0cdd4c584faf"
SAMPLE_RATE = 16_000
WINDOW = 15_600  # samples the model takes at a time, just under a second
MUSIC_CLASS = 132
MAX_WINDOWS = 60


class IsMusic:
    """Most of the track sounds like music."""

    def __init__(self, models_dir: Path, minimum: float, accept: Collection[str] = ()):
        """
        minimum: the lowest acceptable score, from 0 to 1.
        accept: ids of videos to let through whatever they sound like.
        """
        self._models_dir = models_dir
        self._minimum = minimum
        self._accept = accept

    def check(self, track: Track) -> None:
        if track.id in self._accept:
            return
        score = music_score(track.path, model_path(self._models_dir))
        if score < self._minimum:
            raise Rejected(f"doesn't sound like music (score {score:.2f})")


def music_score(path: Path, model: Path) -> float:
    """How much a file sounds like music, averaged over pieces from throughout it."""
    samples = load_mono(path, SAMPLE_RATE)
    windows = len(samples) // WINDOW
    if windows == 0:
        return 0.0
    interpreter = Interpreter(str(model), num_threads=1)
    interpreter.allocate_tensors()
    source = interpreter.get_input_details()[0]
    result = interpreter.get_output_details()[0]
    scores = []
    for i in np.linspace(0, windows - 1, min(windows, MAX_WINDOWS)).astype(int):
        window = samples[i * WINDOW : (i + 1) * WINDOW]
        interpreter.set_tensor(source["index"], window.reshape(source["shape"]))
        interpreter.invoke()
        scores.append(interpreter.get_tensor(result["index"]).ravel()[MUSIC_CLASS])
    return float(np.mean(scores))


def model_path(directory: Path) -> Path:
    """Where the model is, after downloading it if need be."""
    path = directory / "yamnet.tflite"
    if not path.exists():
        with urllib.request.urlopen(MODEL_URL, timeout=60) as response:
            model = response.read()
        if hashlib.sha256(model).hexdigest() != MODEL_SHA256:
            raise RuntimeError("the music model is not the expected file")
        directory.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".partial")
        partial.write_bytes(model)
        partial.replace(path)
    return path
