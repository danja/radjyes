"""Grows the library by downloading random videos from the channel."""

import logging
import random
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol

from radjyes.audio import probe_audio_duration
from radjyes.checks import Check, Rejected
from radjyes.library import Library
from radjyes.models import Analysis, Track, Video
from radjyes.youtube import YouTubeError

log = logging.getLogger(__name__)

STARTER_PAUSE_SECONDS = 30


class Source(Protocol):
    def list_videos(self) -> list[Video]: ...
    def download_audio(self, video: Video, directory: Path) -> Path: ...


class Fetcher:
    def __init__(
        self,
        source: Source,
        library: Library,
        checks: Sequence[Check],
        analyse: Callable[[Path], Analysis],
        copy_new: Callable[[], object] = lambda: None,
        *,
        interval_seconds: float,
        starter_tracks: int,
        catalogue_refresh_seconds: float,
        retry_failed_seconds: float,
    ):
        self._source = source
        self._library = library
        self._checks = checks
        self._analyse = analyse
        self._copy_new = copy_new
        self._interval = interval_seconds
        self._starter_tracks = starter_tracks
        self._catalogue_refresh = catalogue_refresh_seconds
        self._retry_failed = retry_failed_seconds
        self._catalogue: list[Video] = []
        self._catalogue_expires = 0.0
        self._pressing_on = True

    def run(self, stop: threading.Event) -> None:
        """Fetch a track every interval, or quickly while the library is small.

        Not quickly, though, if YouTube is refusing or there is nothing left to get.
        """
        self.analyse_new()
        while not stop.is_set():
            self._pressing_on = False
            try:
                self.fetch_one()
                self.analyse_new()
                self._copy_new()
            except Exception:
                log.exception("fetch failed")
            starting = self._pressing_on and self._library.count() < self._starter_tracks
            stop.wait(min(STARTER_PAUSE_SECONDS, self._interval) if starting else self._interval)

    def fetch_one(self) -> Track | None:
        """Download one random video that we don't have. None if that got nothing."""
        video = self._pick()
        if video is None:
            log.info("nothing new to download")
            return None

        log.info("downloading %s (%s)", video.title, video.id)
        try:
            file = self._source.download_audio(video, self._library.incoming_dir)
        except YouTubeError as e:
            log.warning("could not download %s: %s", video.id, e)
            self._library.record_failure(video, str(e))
            return None
        self._pressing_on = True

        candidate = Track(video.id, video.title, file, probe_audio_duration(file))
        try:
            for check in self._checks:
                check.check(candidate)
        except Rejected as e:
            log.info("rejected %s: %s", video.id, e)
            self._library.reject(video, str(e))
            file.unlink()
            return None
        except Exception:
            file.unlink()  # The check broke, which says nothing about the file.
            raise
        return self._library.add(video, file, candidate.duration)

    def analyse_new(self) -> None:
        """Listen to any tracks where that hasn't been done."""
        for track in self._library.unanalysed():
            try:
                analysis = self._analyse(track.path)
            except Exception:
                log.exception("could not analyse %s", track.path.name)
                analysis = Analysis()
            self._library.set_analysis(track, analysis)
            beats, loudness = analysis.beats, analysis.loudness
            log.info(
                "analysed %s: %s, %s", track.title,
                f"{beats.bpm:.1f} bpm" if beats else "no steady beat",
                f"{loudness.lufs:.1f} LUFS" if loudness else "loudness unknown",
            )

    def _pick(self) -> Video | None:
        self._refresh_catalogue()
        unavailable = self._library.unavailable_ids(self._retry_failed)
        candidates = [v for v in self._catalogue if v.id not in unavailable]
        return random.choice(candidates) if candidates else None

    def _refresh_catalogue(self) -> None:
        if time.monotonic() < self._catalogue_expires:
            return
        try:
            self._catalogue = self._source.list_videos()
        except YouTubeError as e:
            log.warning("could not list the channel: %s", e)
            return  # Carry on with the old list, and try again next time.
        self._catalogue_expires = time.monotonic() + self._catalogue_refresh
        log.info("channel has %d videos", len(self._catalogue))
