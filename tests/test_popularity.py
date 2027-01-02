import random
import threading
import urllib.error
import urllib.request
from collections import Counter

import pytest

import radjyes.popularity as popularity
from radjyes.cues import Cue
from radjyes.hub import Hub
from radjyes.library import Library
from radjyes.mixer import DjMixer
from radjyes.models import Track, Video
from radjyes.popularity import ClickCounter, boosts
from radjyes.selector import RandomSelector
from radjyes.station import Station
from radjyes.web import WebServer


@pytest.fixture
def tracks(library, make_tone):
    return [library.add(Video(id, id), make_tone(f"{id}.opus"), 0.5) for id in "abc"]


@pytest.fixture
def station():
    return Station(DjMixer(0), lambda bpm: None, Hub(1, 1), 192)


def clicks(library):
    rows = library._read("SELECT id, start, elapsed FROM clicks ORDER BY rowid")
    return [tuple(row) for row in rows]


def test_boost_grows_gradually_up_to_the_most():
    def boost(clicked):
        others = {str(n): (100, 0) for n in range(200)}
        return boosts({"a": (10, clicked), **others}, 4)["a"]

    values = [boost(n) for n in (0, 1, 2, 5, 20, 1000)]
    assert values == sorted(values)
    assert values[0] == 1 and 1.3 < values[1] < 1.6 and values[3] == pytest.approx(2.5, abs=0.1)
    assert 3.9 < values[-1] < 4


def test_boost_is_for_more_clicks_than_usual_for_the_plays():
    result = boosts({"often": (100, 10), "seldom": (10, 10), "never": (100, 0)}, 4)
    assert result["seldom"] > 2
    assert result["often"] < 1.9
    assert result["never"] == 1


def test_no_boost_without_clicks_or_plays_or_when_turned_off():
    assert boosts({}, 4) == {}
    assert boosts({"a": (0, 0), "b": (5, 0)}, 4) == {"a": 1, "b": 1}
    assert boosts({"a": (1, 50), "b": (5, 0)}, 1) == {"a": 1, "b": 1}


def test_counts_clicks_on_what_the_page_shows(library, tracks, station):
    a, b, c = tracks
    station._announce(a, 12.5)
    station._announce(b, 40)
    counter = ClickCounter(library, station)
    assert counter.click("a") and counter.click("b")
    assert not counter.click("c") and not counter.click("")
    (first, second) = clicks(library)
    assert first == ("a", 12.5, None)  # no longer playing
    assert second[:2] == ("b", 40) and 0 <= second[2] < 1
    assert library.play_and_click_counts() == {"a": (0, 1), "b": (0, 1), "c": (0, 0)}


def test_repeated_clicks_count_once_in_a_while(library, tracks, station, monkeypatch):
    station._announce(tracks[0])
    counter = ClickCounter(library, station)
    assert all(counter.click("a") for _ in range(5))
    assert len(clicks(library)) == 1
    monkeypatch.setattr(popularity, "SECONDS_BETWEEN_CLICKS", 0)
    assert counter.click("a")
    assert len(clicks(library)) == 2


def test_counts_survive_a_restart(tmp_path, make_tone):
    library = Library(tmp_path / "data")
    track = library.add(Video("a", "a"), make_tone("a.opus"), 0.5)
    library.mark_played(track)
    library.mark_played(track)
    library.record_click(track, 3, None)
    library.close()
    again = Library(tmp_path / "data")
    assert again.play_and_click_counts() == {"a": (2, 1)}
    again.close()


def test_clicked_tracks_are_played_more_and_the_rest_still_are(library, tmp_path):
    random.seed(1)
    file = tmp_path / "x"
    for n in range(40):
        file.write_bytes(b"")
        library.add(Video(str(n), str(n)), file, 1)
    favourite = library.tracks()[0]

    def played(boost):
        selector = RandomSelector(library, click_boost=boost)
        return Counter(selector.next_track().id for _ in range(1200))

    library.record_click(favourite, 0, None)
    usual = played(1)
    assert usual[favourite.id] == pytest.approx(30, abs=10)
    for _ in range(200):
        library.record_click(favourite, 0, None)
    boosted = played(4)
    assert 2.5 < boosted[favourite.id] / 30 < 4.5
    assert len(boosted) == 40 and min(boosted.values()) > 15


def test_mixer_says_where_pieces_start(make_tone):
    track = Track("a", "A", make_tone("a.wav", 4), 4)
    cues = iter([Cue(track, 1, 1), Cue(track, 2.5, 1)])
    starts = []
    for block in DjMixer(0).mix(lambda bpm: next(cues, None)):
        if block.track is None:
            break
        starts.append(block.start)
    assert sorted(set(starts)) == [1, 2.5] and starts == sorted(starts)


def test_clicks_over_http():
    seen = []

    def click(id):
        seen.append(id)
        return id == "a-_1"

    server = WebServer(("127.0.0.1", 0), Hub(1, 1), lambda: {}, click=click)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def get(query, method="GET", **headers):
        url = f"http://127.0.0.1:{server.server_port}/api/click{query}"
        request = urllib.request.Request(url, headers=headers, method=method)
        try:
            return urllib.request.urlopen(request, timeout=5).status
        except urllib.error.HTTPError as e:
            return e.code

    try:
        assert get("?id=a-_1") == 204
        assert get("?id=a-_1", **{"Sec-Fetch-Site": "same-origin"}) == 204
        assert get("?id=other") == 404 and get("") == 404
        assert seen == ["a-_1", "a-_1", "other", ""]
        # Neither other sites nor link checkers count.
        assert get("?id=a-_1", **{"Sec-Fetch-Site": "cross-site"}) == 403
        assert get("?id=a-_1", method="HEAD") == 404
        assert len(seen) == 4
    finally:
        server.shutdown()
        server.server_close()
