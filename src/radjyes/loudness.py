"""Measures how loud tracks are, and by how much to turn them up or down."""

import re
import subprocess
from pathlib import Path

from radjyes.audio import FFMPEG_MEASURE, PEAK_CEILING_DB
from radjyes.models import Loudness

SILENCE_LUFS = -70
# How far the peaks of a quiet track may be pushed into the limiter.
MAX_LIMITING_DB = 6


def measure_loudness(path: Path) -> Loudness | None:
    """None if the file is silent or can't be read."""
    result = subprocess.run(
        [*FFMPEG_MEASURE, "-i", str(path), "-vn",
         "-af", "ebur128=peak=sample:framelog=quiet", "-f", "null", "-"],
        stdin=subprocess.DEVNULL, capture_output=True, text=True,
    )
    lufs = re.findall(r"^\s+I:\s+(-?[\d.]+) LUFS", result.stderr, re.MULTILINE)
    peak = re.findall(r"^\s+Peak:\s+(-?[\d.]+) dBFS", result.stderr, re.MULTILINE)
    if not lufs or not peak or float(lufs[-1]) <= SILENCE_LUFS:
        return None
    return Loudness(float(lufs[-1]), float(peak[-1]))


def gain_to_reach(target: float, loudness: Loudness) -> float:
    """In dB. Less than it takes, if the peaks would suffer too much."""
    return min(target - loudness.lufs, PEAK_CEILING_DB + MAX_LIMITING_DB - loudness.peak)
