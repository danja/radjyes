import shutil
import threading

import pytest

from radjyes.checks import HasAudio, Rejected
from radjyes.fetcher import Fetcher
from radjyes.models import Analysis, BeatGrid, Video
from radjyes.youtube import YouTubeError


class FakeSource:
    def __init__(self, files):
        self.files = files  # video id -> file, or None for a failing download
        self.downloads = []

    def list_videos(self):
        return [Video(id, f"Title {id}") for id in self.files]

    def download_audio(self, video, directory):
        self.downloads.append(video.id)
        if self.files[video.id] is None:
            raise YouTubeError("unavailable")
        directory.mkdir(exist_ok=True)
        return shutil.copy(self.files[video.id], directory / f"{video.id}.opus")


def make_fetcher(source, library, checks=None, analyse=lambda path: Analysis()):
    return Fetcher(
        source, library, [HasAudio()] if checks is None else checks, analyse,
        interval_seconds=1, starter_tracks=1,
        catalogue_refresh_seconds=3600, retry_failed_seconds=3600,
    )


def test_downloads_each_video_only_once(library, make_tone):
    tone = make_tone()
    source = FakeSource({"a": tone, "b": tone, "c": tone})
    fetcher = make_fetcher(source, library)
    results = [fetcher.fetch_one() for _ in range(5)]
    assert sorted(source.downloads) == ["a", "b", "c"]
    assert results[3:] == [None, None]
    assert library.count() == 3
    assert all(track.duration > 0.4 for track in library.tracks())


def test_failed_download_is_not_retried_at_once(library):
    source = FakeSource({"a": None})
    fetcher = make_fetcher(source, library)
    assert fetcher.fetch_one() is None
    assert fetcher.fetch_one() is None
    assert source.downloads == ["a"]


def test_file_without_audio_is_rejected_and_removed(library, tmp_path):
    junk = tmp_path / "junk"
    junk.write_text("not audio")
    assert make_fetcher(FakeSource({"a": junk}), library).fetch_one() is None
    assert library.count() == 0
    assert list(library.incoming_dir.iterdir()) == []
    assert library.unavailable_ids(-1) == {"a"}


def test_broken_check_leaves_nothing_behind(library, make_tone):
    class Broken:
        def check(self, track):
            raise OSError("no network")

    with pytest.raises(OSError):
        make_fetcher(FakeSource({"a": make_tone()}), library, [Broken()]).fetch_one()
    assert list(library.incoming_dir.iterdir()) == []
    assert library.unavailable_ids(3600) == set()


def test_extra_checks_can_reject(library, make_tone):
    class NotMusic:
        def check(self, track):
            raise Rejected("not music")

    source = FakeSource({"a": make_tone()})
    assert make_fetcher(source, library, [NotMusic()]).fetch_one() is None
    assert library.count() == 0


def test_each_track_is_analysed_once_even_if_that_fails(library, make_tone):
    calls = []

    def analyse(path):
        calls.append(path.name[0])
        if path.name.startswith("title-b"):
            raise ValueError("odd file")
        return Analysis(BeatGrid(120, 0.25))

    tone = make_tone()
    fetcher = make_fetcher(FakeSource({"a": tone, "b": tone}), library, None, analyse)
    fetcher.fetch_one()
    fetcher.fetch_one()
    fetcher.analyse_new()
    fetcher.analyse_new()
    assert len(calls) == 2
    assert {t.id: t.beats for t in library.tracks()} == {"a": BeatGrid(120, 0.25), "b": None}


@pytest.mark.parametrize("available, quickly", [(3, True), (1, False), (0, False)])
def test_hurries_only_while_it_is_getting_somewhere(
    library, make_tone, monkeypatch, available, quickly
):
    monkeypatch.setattr("radjyes.fetcher.STARTER_PAUSE_SECONDS", 0.01)
    tone = make_tone()
    # Without any that work, the first refusal is enough to slow it down.
    files = {id: tone for id in "abc"[:available]} or {"x": None, "y": None}
    source = FakeSource(files)
    fetcher = Fetcher(
        source, library, [], lambda path: Analysis(), interval_seconds=60,
        starter_tracks=3 if quickly else 100,
        catalogue_refresh_seconds=3600, retry_failed_seconds=3600,
    )
    waits = []

    class Stop(threading.Event):
        def wait(self, timeout=None):
            waits.append(timeout)
            if timeout == 60:
                self.set()

    runner = threading.Thread(target=fetcher.run, args=(Stop(),), daemon=True)
    runner.start()
    runner.join(10)
    assert not runner.is_alive()
    assert waits == {3: [0.01, 0.01, 60], 1: [0.01, 60], 0: [60]}[available]
    assert len(source.downloads) == max(available, 1)
