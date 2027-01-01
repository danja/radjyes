"""The record of what has been downloaded, rejected, failed and played.

Each finished track has a small JSON file beside it, with its title and beats. So the
tracks directory is complete in itself: copied to another machine, it can be played
there.
"""

import json
import logging
import re
import sqlite3
import threading
import time
import unicodedata
from collections.abc import Iterable
from dataclasses import asdict, replace
from pathlib import Path

from radjyes.models import BeatGrid, Track, Video

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    filename    TEXT NOT NULL,
    duration    REAL,
    added_at    REAL NOT NULL,
    last_played REAL
);
-- One for each track that has been analysed. Empty values if it has no steady beat.
CREATE TABLE IF NOT EXISTS beats (
    id    TEXT PRIMARY KEY,
    bpm   REAL,
    first REAL
);
-- Videos not to download: for good if rejected by a check, for a while if failed.
CREATE TABLE IF NOT EXISTS skipped (
    id       TEXT PRIMARY KEY,
    title    TEXT NOT NULL,
    reason   TEXT NOT NULL,
    rejected INTEGER NOT NULL,
    at       REAL NOT NULL
);
"""


MAX_SLUG_LENGTH = 80


def track_filename(video: Video, suffix: str) -> str:
    """A readable name needing no shell quoting, such as `slow-gel_TG4ajWYB0CM.opus`.

    The video id keeps names unique and says where the file came from.
    """
    title = unicodedata.normalize("NFKD", re.sub("['\u2019]", "", video.title))
    words = re.findall("[a-z0-9]+", title.encode("ascii", "ignore").decode().lower())
    slug = "-".join(words)[:MAX_SLUG_LENGTH].strip("-") or "untitled"
    return f"{slug}_{video.id}{suffix}"


def _description(track: Path) -> Path:
    return track.with_suffix(".json")


class Library:
    """Safe to share between threads."""

    def __init__(self, data_dir: Path):
        self.tracks_dir = data_dir / "tracks"
        self.incoming_dir = data_dir / "incoming"
        self.tracks_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(data_dir / "library.db", check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)
        self.match_files()

    def add(self, video: Video, file: Path, duration: float | None) -> Track:
        """Move a downloaded file into the library."""
        destination = self.tracks_dir / track_filename(video, file.suffix)
        file.replace(destination)
        self._write(
            "INSERT OR REPLACE INTO tracks (id, title, filename, duration, added_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (video.id, video.title, destination.name, duration, time.time()),
        )
        self._write("DELETE FROM skipped WHERE id = ?", (video.id,))
        return Track(video.id, video.title, destination, duration)

    def reject(self, video: Video, reason: str) -> None:
        """Never download this video again."""
        self._skip(video, reason, rejected=True)

    def remove(self, track: Track, reason: str) -> None:
        """Delete a track, and never download it again."""
        self.reject(Video(track.id, track.title), reason)
        _description(track.path).unlink(missing_ok=True)  # or it would be taken in again
        self._write("DELETE FROM tracks WHERE id = ?", (track.id,))
        track.path.unlink(missing_ok=True)

    def rejected(self) -> list[tuple[Video, str]]:
        """Rejected videos and the reasons, latest first."""
        rows = self._read("SELECT * FROM skipped WHERE rejected = 1 ORDER BY at DESC")
        return [(Video(r["id"], r["title"]), r["reason"]) for r in rows]

    def forgive(self, ids: Iterable[str]) -> None:
        """Let these videos be downloaded after all."""
        for id in ids:
            self._write("DELETE FROM skipped WHERE id = ?", (id,))

    def record_failure(self, video: Video, reason: str) -> None:
        """Leave this video alone for a while."""
        self._skip(video, reason, rejected=False)

    def unavailable_ids(self, retry_failed_seconds: float) -> set[str]:
        """Videos not to download now: already here, rejected, or recently failed."""
        rows = self._read(
            "SELECT id FROM tracks UNION"
            " SELECT id FROM skipped WHERE rejected = 1 OR at > ?",
            (time.time() - retry_failed_seconds,),
        )
        return {row["id"] for row in rows}

    def tracks(self) -> list[Track]:
        """All tracks, least recently played first and unplayed before those."""
        rows = self._read(
            "SELECT * FROM tracks LEFT JOIN beats USING (id)"
            " ORDER BY last_played NULLS FIRST, added_at"
        )
        return [self._track(row) for row in rows]

    def unanalysed(self) -> list[Track]:
        """Tracks whose beats have not been looked for."""
        rows = self._read(
            "SELECT *, NULL AS bpm FROM tracks WHERE id NOT IN (SELECT id FROM beats)"
        )
        return [self._track(row) for row in rows]

    def set_beats(self, track: Track, beats: BeatGrid | None) -> None:
        self._write(
            "INSERT OR REPLACE INTO beats (id, bpm, first) VALUES (?, ?, ?)",
            (track.id, beats and beats.bpm, beats and beats.first),
        )
        self._describe(replace(track, beats=beats))

    def match_files(self) -> None:
        """Take in tracks copied here from elsewhere, and forget any that have gone."""
        tracks = self.tracks()
        unfinished = {track.id for track in self.unanalysed()}
        for track in tracks:
            if not track.path.is_file():
                self._write("DELETE FROM tracks WHERE id = ?", (track.id,))
            elif track.id not in unfinished and not _description(track.path).exists():
                self._describe(track)
        known = {_description(track.path) for track in tracks}
        for file in self.tracks_dir.glob("*.json"):
            if file not in known:
                self._take_in(file)

    def count(self) -> int:
        return self._read("SELECT COUNT(*) AS n FROM tracks")[0]["n"]

    def mark_played(self, track: Track) -> None:
        self._write("UPDATE tracks SET last_played = ? WHERE id = ?", (time.time(), track.id))

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _track(self, row: sqlite3.Row) -> Track:
        beats = BeatGrid(row["bpm"], row["first"]) if row["bpm"] else None
        path = self.tracks_dir / row["filename"]
        return Track(row["id"], row["title"], path, row["duration"], beats)

    def _describe(self, track: Track) -> None:
        """Write the file that goes beside a track."""
        description = {
            "id": track.id,
            "title": track.title,
            "file": track.path.name,
            "duration": track.duration,
            "beats": asdict(track.beats) if track.beats else None,
        }
        file = _description(track.path)
        partial = file.with_name(f".{file.name}.partial")
        partial.write_text(json.dumps(description, indent=2, ensure_ascii=False) + "\n")
        partial.replace(file)

    def _take_in(self, file: Path) -> None:
        """Add a track that came with its description, if all of it is here."""
        try:
            d = json.loads(file.read_text())
            path = self.tracks_dir / Path(d["file"]).name
            beats = BeatGrid(**d["beats"]) if d["beats"] else None
            row = (d["id"], d["title"], path.name, d["duration"], time.time())
        except (ValueError, KeyError, TypeError) as e:
            log.warning("ignoring %s: %r", file.name, e)
            return
        if not path.is_file():
            return  # Probably still being copied.
        self._write(
            "INSERT OR REPLACE INTO tracks (id, title, filename, duration, added_at)"
            " VALUES (?, ?, ?, ?, ?)",
            row,
        )
        self._write(
            "INSERT OR REPLACE INTO beats (id, bpm, first) VALUES (?, ?, ?)",
            (d["id"], beats and beats.bpm, beats and beats.first),
        )
        log.info("new track: %s", d["title"])

    def _skip(self, video: Video, reason: str, rejected: bool) -> None:
        self._write(
            "INSERT OR REPLACE INTO skipped (id, title, reason, rejected, at)"
            " VALUES (?, ?, ?, ?, ?)",
            (video.id, video.title, reason, int(rejected), time.time()),
        )

    def _read(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _write(self, sql: str, args: tuple = ()) -> None:
        with self._lock, self._db:
            self._db.execute(sql, args)
