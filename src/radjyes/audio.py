"""The ffmpeg side of things: probing, decoding to PCM and encoding to MP3.

Inside the station, audio is always stereo 32 bit float PCM at 48 kHz. Every
decoder produces that and every mixer works on it, so files of any format mix.
"""

import logging
import subprocess
from collections.abc import Iterator, Sequence
from pathlib import Path

import numpy as np

from radjyes.tempo import TempoCurve

log = logging.getLogger(__name__)

SAMPLE_RATE = 48_000
CHANNELS = 2
BYTES_PER_FRAME = CHANNELS * 4
BYTES_PER_SECOND = SAMPLE_RATE * BYTES_PER_FRAME
BLOCK_BYTES = BYTES_PER_SECOND // 10
PEAK_CEILING_DB = -1
LIMITER = f"alimiter=limit={10 ** (PEAK_CEILING_DB / 20):.4f}:level=false:latency=true"

PCM_FORMAT = ["-f", "f32le", "-ar", str(SAMPLE_RATE), "-ac", str(CHANNELS)]
FFMPEG_MEASURE = ["ffmpeg", "-hide_banner", "-nostdin"]  # its results are log messages
FFMPEG = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin"]


def silence(seconds: float) -> bytes:
    return bytes(int(SAMPLE_RATE * seconds) * BYTES_PER_FRAME)


def probe_audio_duration(path: Path) -> float | None:
    """Length in seconds, or None if the file has no readable audio."""
    result = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "a:0",
            "-show_entries", "stream=codec_name:format=duration",
            "-of", "default=noprint_wrappers=1", str(path),
        ],
        capture_output=True, text=True, stdin=subprocess.DEVNULL,
    )
    values = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    if result.returncode != 0 or "codec_name" not in values:
        return None
    try:
        return float(values["duration"])
    except (KeyError, ValueError):
        return None


def decode(
    path: Path,
    start: float = 0,
    seconds: float | None = None,
    tempo: TempoCurve = TempoCurve.steady(),
    gain_db: float = 0,
    effects: Sequence[str] = (),
) -> Iterator[bytes]:
    """Yield a file's audio, or part of it, as PCM blocks of a tenth of a second.

    `start` and `seconds` are in the file's own time. Changing the tempo leaves the
    pitch alone. Turning a file up doesn't push its peaks over the limit. `effects` are
    ffmpeg filters, and hear the changed tempo.
    """
    filters = []
    if tempo != TempoCurve.steady():
        filters.append(_stretch_filter(tempo))
    filters += effects
    if gain_db:
        filters.append(f"volume={gain_db:.2f}dB")
    if gain_db > 0:
        filters.append(LIMITER)
    filtering = ["-af", ",".join(filters)] if filters else []
    section = ["-ss", f"{start:.3f}"] if start else []
    if seconds is not None:
        section += ["-t", f"{seconds:.3f}"]
    process = subprocess.Popen(
        [*FFMPEG, *section, "-i", str(path), "-vn", *filtering, *PCM_FORMAT, "pipe:1"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
    )
    try:
        while block := process.stdout.read(BLOCK_BYTES):
            yield block
        if process.wait() != 0:
            log.warning("ffmpeg had trouble decoding %s", path.name)
    finally:
        process.kill()
        process.stdout.close()
        process.wait()


def _stretch_filter(tempo: TempoCurve) -> str:
    stretch = f"rubberband=tempo={tempo.first_rate:.6f}"
    changes = ";".join(
        f"{time:.3f} rubberband tempo {rate:.6f}" for time, rate in tempo.steps[1:]
    )
    return f"asendcmd=c='{changes}',{stretch}" if changes else stretch


def load_mono(path: Path, sample_rate: int) -> np.ndarray:
    """A whole file as mono samples, for analysis."""
    result = subprocess.run(
        [*FFMPEG, "-i", str(path), "-vn", "-f", "f32le", "-ar", str(sample_rate),
         "-ac", "1", "pipe:1"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
    )
    return np.frombuffer(result.stdout, dtype="<f4")


class Mp3Encoder:
    """One long-running ffmpeg, so that listeners hear a single endless stream."""

    def __init__(self, bitrate_kbps: int):
        self._process = subprocess.Popen(
            [
                *FFMPEG, *PCM_FORMAT, "-i", "pipe:0",
                "-c:a", "libmp3lame", "-b:a", f"{bitrate_kbps}k",
                "-write_xing", "0", "-id3v2_version", "0",
                "-flush_packets", "1", "-f", "mp3", "pipe:1",
            ],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        )

    def write(self, pcm: bytes) -> None:
        self._process.stdin.write(pcm)
        self._process.stdin.flush()

    def output(self) -> Iterator[bytes]:
        while chunk := self._process.stdout.read1(65536):
            yield chunk

    def close(self) -> None:
        self._process.kill()
        try:
            self._process.stdin.close()
        except BrokenPipeError:
            pass
        self._process.wait()
