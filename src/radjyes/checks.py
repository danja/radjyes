"""Checks a download must pass before it joins the library.

To add one, write a class with a `check` method that raises `Rejected`, and add it
to `make_checks` in `cli.py`.
"""

from typing import Protocol

from radjyes.audio import probe_audio_duration
from radjyes.models import Track


class Rejected(Exception):
    """The file should not be played, and its video never downloaded again."""


class Check(Protocol):
    def check(self, track: Track) -> None:
        """Raise `Rejected`, with the reason, if the track is unsuitable."""


class HasAudio:
    """The file has an audio stream that ffmpeg recognises."""

    def check(self, track: Track) -> None:
        if probe_audio_duration(track.path) is None:
            raise Rejected("no readable audio")
