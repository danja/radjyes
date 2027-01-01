"""What the station deals in: channel videos, local tracks and their beats."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Video:
    """A video on the channel, not necessarily downloaded."""

    id: str
    title: str

    @property
    def url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.id}"


@dataclass(frozen=True)
class BeatGrid:
    """A steady tempo, with beats at `first + n * period` seconds."""

    bpm: float
    first: float

    @property
    def period(self) -> float:
        return 60 / self.bpm


@dataclass(frozen=True)
class Track(Video):
    """A video whose audio has been downloaded."""

    path: Path
    duration: float | None = None
    beats: BeatGrid | None = None
