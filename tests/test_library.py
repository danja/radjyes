import json
import shutil

import pytest

from radjyes.library import Library, track_filename
from radjyes.models import Analysis, BeatGrid, Loudness, Video
from radjyes.selector import RandomSelector


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Slow Gel", "slow-gel_abc-_123.opus"),
        ("2026-12-31 (krok)", "2026-12-31-krok_abc-_123.opus"),
        ("You can\u2019t come in", "you-cant-come-in_abc-_123.opus"),
        ("../etc/passwd; rm *", "etc-passwd-rm_abc-_123.opus"),
        ("Caf\u00e9 \u266b", "cafe_abc-_123.opus"),
        ("\u266b\u266b", "untitled_abc-_123.opus"),
        ("x" * 300, "x" * 80 + "_abc-_123.opus"),
    ],
)
def test_filenames_are_readable_and_safe(title, expected):
    assert track_filename(Video("abc-_123", title), ".opus") == expected


def test_add_moves_file_and_marks_video_unavailable(library, make_tone):
    source = make_tone("a.opus")
    track = library.add(Video("a", "Song A"), source, 0.5)
    assert not source.exists()
    assert track.path == library.tracks_dir / "song-a_a.opus"
    assert library.tracks() == [track]
    assert library.unavailable_ids(3600) == {"a"}


def test_failures_expire_but_rejections_do_not(library):
    library.record_failure(Video("failed", "F"), "network")
    library.reject(Video("rejected", "R"), "not music")
    assert library.unavailable_ids(3600) == {"failed", "rejected"}
    assert library.unavailable_ids(-1) == {"rejected"}


def test_tracks_deleted_from_disk_are_forgotten_on_restart(tmp_path, make_tone):
    library = Library(tmp_path / "d")
    library.add(Video("a", "A"), make_tone("a.opus"), 0.5).path.unlink()
    library.close()
    reopened = Library(tmp_path / "d")
    assert reopened.count() == 0
    reopened.close()


def test_removed_tracks_stay_away_until_forgiven(library, make_tone):
    track = library.add(Video("a", "A"), make_tone("a.opus"), 0.5)
    library.remove(track, "not music")
    assert not track.path.exists()
    assert (library.count(), library.rejected()) == (0, [(Video("a", "A"), "not music")])
    assert library.unavailable_ids(-1) == {"a"}
    library.forgive(["a"])
    assert library.unavailable_ids(-1) == set()


def finished(library, make_tone, id, beats=BeatGrid(120, 0.25)):
    track = library.add(Video(id, f"Title \u266b {id}"), make_tone(f"{id}.opus"), 0.5)
    library.set_analysis(track, Analysis(beats, Loudness(-20, -3)))
    return library.tracks()[-1]


def test_copied_tracks_are_taken_in_with_title_and_beats(library, make_tone, tmp_path):
    a = finished(library, make_tone, "a")
    b = finished(library, make_tone, "b", beats=None)
    other = Library(tmp_path / "other")
    for file in library.tracks_dir.iterdir():
        shutil.copy(file, other.tracks_dir)
    other.match_files()
    copied = {t.id: (t.title, t.duration, t.beats, t.loudness, t.path.name) for t in other.tracks()}
    assert copied == {t.id: (t.title, t.duration, t.beats, t.loudness, t.path.name) for t in (a, b)}
    assert other.unanalysed() == []

    other.tracks()[0].path.unlink()
    other.match_files()
    assert other.count() == 1
    other.close()


def test_half_copied_and_damaged_tracks_wait(library, make_tone, tmp_path):
    a = finished(library, make_tone, "a")
    other = Library(tmp_path / "other")
    (other.tracks_dir / "bad.json").write_text('{"id": "x"')
    shutil.copy(a.path.with_suffix(".json"), other.tracks_dir)
    other.match_files()
    assert other.count() == 0
    shutil.copy(a.path, other.tracks_dir)
    other.match_files()
    assert other.count() == 1
    other.close()


def test_tracks_from_before_get_descriptions(tmp_path, make_tone):
    library = Library(tmp_path / "d")
    description = finished(library, make_tone, "a").path.with_suffix(".json")
    description.unlink()
    library.close()
    Library(tmp_path / "d").close()
    assert description.exists()


def test_removed_tracks_are_not_taken_in_again(library, make_tone):
    library.remove(finished(library, make_tone, "a"), "not music")
    library.match_files()
    assert library.count() == 0
    assert list(library.tracks_dir.iterdir()) == []


def test_station_on_air_picks_up_copied_tracks(library, make_tone, tmp_path):
    other = Library(tmp_path / "other")
    selector = RandomSelector(other)
    assert selector.next_track() is None
    for id in "ab":
        finished(library, make_tone, id)
        for file in library.tracks_dir.glob(f"*_{id}.*"):
            shutil.copy(file, other.tracks_dir)
        assert selector.next_track().id == id  # unplayed, so first in line
    other.close()


def test_changed_descriptions_are_taken_in_again(library, make_tone, tmp_path):
    other = Library(tmp_path / "other")
    track = finished(library, make_tone, "a", beats=None)
    for file in library.tracks_dir.iterdir():
        shutil.copy2(file, other.tracks_dir)
    other.match_files()
    other.mark_played(other.tracks()[0])
    library.set_analysis(track, Analysis(BeatGrid(99, 0.1), Loudness(-9, 0)))
    shutil.copy2(track.path.with_suffix(".json"), other.tracks_dir)
    other.match_files()
    updated = other.tracks()[0]
    assert (updated.beats, updated.loudness) == (BeatGrid(99, 0.1), Loudness(-9, 0))
    assert other._read("SELECT last_played FROM tracks")[0]["last_played"]
    other.close()


def test_analysis_by_an_older_version_is_done_again(library, make_tone, tmp_path):
    finished(library, make_tone, "a")
    other = Library(tmp_path / "other")
    for file in library.tracks_dir.iterdir():
        text = file.read_bytes()
        if file.suffix == ".json":
            old = json.loads(text)
            del old["loudness"]
            text = json.dumps(old).encode()
        (other.tracks_dir / file.name).write_bytes(text)
    other.match_files()
    assert [track.id for track in other.unanalysed()] == ["a"]
    other.close()
