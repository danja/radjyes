"""The record of what has been downloaded, rejected, failed and played.

Each finished track has a small JSON file beside it, with its title and analysis. So
the tracks directory is complete in itself: copied to another machine, it can be played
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

from radjyes.models import Analysis, BeatGrid, Loudness, Track, Video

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
-- One for each track that has been analysed. Empty values for what it doesn't have.
CREATE TABLE IF NOT EXISTS analysis (
    id    TEXT PRIMARY KEY,
    bpm   REAL,
    first REAL,
    lufs  REAL,
    peak  REAL
);
DROP TABLE IF EXISTS beats;  -- what came before it, easily worked out again
-- Videos not to download: for good if rejected by a check, for a while if failed.
CREATE TABLE IF NOT EXISTS skipped (
    id       TEXT PRIMARY KEY,
    title    TEXT NOT NULL,
    reason   TEXT NOT NULL,
    rejected INTEGER NOT NULL,
    at       REAL NOT NULL
);
-- How many pieces of each track have been played, since this began to be counted.
CREATE TABLE IF NOT EXISTS plays (
    id    TEXT PRIMARY KEY,
    count INTEGER NOT NULL
);
-- Clicks on links to tracks. Nothing about who made them.
CREATE TABLE IF NOT EXISTS clicks (
    id      TEXT NOT NULL,
    at      REAL NOT NULL,
    start   REAL NOT NULL,  -- where in the track the piece that was heard began
    elapsed REAL            -- how long it had been playing, if it still was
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
        self._taken_in: dict[Path, int] = {}  # descriptions, and when they changed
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
            "SELECT * FROM tracks LEFT JOIN analysis USING (id)"
            " ORDER BY last_played NULLS FIRST, added_at"
        )
        return [self._track(row) for row in rows]

    def unanalysed(self) -> list[Track]:
        """Tracks that have not been listened to yet."""
        rows = self._read(
            "SELECT * FROM tracks LEFT JOIN analysis USING (id)"
            " WHERE id NOT IN (SELECT id FROM analysis)"
        )
        return [self._track(row) for row in rows]

    def set_analysis(self, track: Track, analysis: Analysis) -> None:
        self._save_analysis(track.id, analysis)
        self._describe(
            replace(track, beats=analysis.beats, loudness=analysis.loudness)
        )

    def match_files(self) -> None:
        """Take in tracks copied here from elsewhere, and forget any that have gone.

        A description that has changed is taken in again.
        """
        tracks = self.tracks()
        unfinished = {track.id for track in self.unanalysed()}
        for track in tracks:
            if not track.path.is_file():
                self._write("DELETE FROM tracks WHERE id = ?", (track.id,))
                self._taken_in.pop(_description(track.path), None)
            elif track.id not in unfinished and not _description(track.path).exists():
                self._describe(track)
        known = {track.id for track in tracks}
        for file in self.tracks_dir.glob("*.json"):
            try:
                changed = file.stat().st_mtime_ns
                if self._taken_in.get(file) != changed and self._take_in(file, known):
                    self._taken_in[file] = changed
            except FileNotFoundError:
                pass  # Removed just now.

    def count(self) -> int:
        return self._read("SELECT COUNT(*) AS n FROM tracks")[0]["n"]

    def mark_played(self, track: Track) -> None:
        self._write("UPDATE tracks SET last_played = ? WHERE id = ?", (time.time(), track.id))
        self._write(
            "INSERT INTO plays (id, count) VALUES (?, 1)"
            " ON CONFLICT (id) DO UPDATE SET count = count + 1",
            (track.id,),
        )

    def record_click(self, track: Track, start: float, elapsed: float | None) -> None:
        """start, elapsed: in seconds, for the piece of it that was heard."""
        self._write(
            "INSERT INTO clicks (id, at, start, elapsed) VALUES (?, ?, ?, ?)",
            (track.id, time.time(), start, elapsed),
        )

    def play_and_click_counts(self) -> dict[str, tuple[int, int]]:
        """For each track by id."""
        rows = self._read(
            "SELECT id, COALESCE(plays.count, 0) AS plays,"
            " (SELECT COUNT(*) FROM clicks WHERE clicks.id = tracks.id) AS clicks"
            " FROM tracks LEFT JOIN plays USING (id)"
        )
        return {row["id"]: (row["plays"], row["clicks"]) for row in rows}

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _track(self, row: sqlite3.Row) -> Track:
        beats = BeatGrid(row["bpm"], row["first"]) if row["bpm"] else None
        loudness = None
        if row["lufs"] is not None:
            loudness = Loudness(row["lufs"], row["peak"])
        path = self.tracks_dir / row["filename"]
        return Track(row["id"], row["title"], path, row["duration"], beats, loudness)

    def _describe(self, track: Track) -> None:
        """Write the file that goes beside a track."""
        description = {
            "id": track.id,
            "title": track.title,
            "file": track.path.name,
            "duration": track.duration,
            "beats": track.beats and asdict(track.beats),
            "loudness": track.loudness and asdict(track.loudness),
        }
        file = _description(track.path)
        partial = file.with_name(f".{file.name}.partial")
        partial.write_text(json.dumps(description, indent=2, ensure_ascii=False) + "\n")
        partial.replace(file)

    def _take_in(self, file: Path, known: set[str]) -> bool:
        """Add or update a track from its description. False if it isn't all here."""
        try:
            d = json.loads(file.read_text())
            path = self.tracks_dir / Path(d["file"]).name
            analysis = None
            if "loudness" in d:  # It isn't if an older version did the analysis.
                analysis = Analysis(
                    d["beats"] and BeatGrid(**d["beats"]),
                    d["loudness"] and Loudness(**d["loudness"]),
                )
            row = (d["id"], d["title"], path.name, d["duration"], time.time())
        except (ValueError, KeyError, TypeError) as e:
            log.warning("ignoring %s: %r", file.name, e)
            return True
        if not path.is_file():
            return False  # Probably still being copied.
        self._write(
            "INSERT INTO tracks (id, title, filename, duration, added_at)"
            " VALUES (?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET"
            " title = excluded.title, filename = excluded.filename,"
            " duration = excluded.duration",
            row,
        )
        if analysis:
            self._save_analysis(d["id"], analysis)
        if d["id"] not in known:
            log.info("new track: %s", d["title"])
        return True

    def _save_analysis(self, id: str, analysis: Analysis) -> None:
        beats, loudness = analysis.beats, analysis.loudness
        self._write(
            "INSERT OR REPLACE INTO analysis (id, bpm, first, lufs, peak)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                id,
                beats and beats.bpm,
                beats and beats.first,
                loudness and loudness.lufs,
                loudness and loudness.peak,
            ),
        )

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
