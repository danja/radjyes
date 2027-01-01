import itertools
import random
import subprocess
import threading
import time
import urllib.error
import urllib.request

import numpy as np
import pytest

from radjyes.audio import BYTES_PER_SECOND
from radjyes.cues import Cue, RandomSection
from radjyes.hub import Hub
from radjyes.mixer import DjMixer, crossfade
from radjyes.models import Track, Video
from radjyes.selector import RandomSelector
from radjyes.station import Station
from radjyes.web import WebServer


def test_selector_never_repeats_back_to_back(library, make_tone):
    for id in "abcd":
        library.add(Video(id, id), make_tone(f"{id}.opus"), 0.5)
    selector = RandomSelector(library)
    played = [selector.next_track().id for _ in range(40)]
    assert set(played) == set("abcd")
    assert all(a != b for a, b in itertools.pairwise(played))


def play(mixer, tracks):
    """What the mixer plays: (track, seconds) for each, until it runs out."""
    queue = iter(tracks)
    done = object()

    def next_track(bpm):
        track = next(queue, done)
        if track is done:
            raise EndOfTest
        return track

    played = []
    try:
        for block in mixer.mix(next_track):
            seconds = len(block.pcm) / BYTES_PER_SECOND
            assert seconds <= 1
            if played and played[-1][0] == block.track:
                played[-1][1] += seconds
            else:
                played.append([block.track, seconds])
    except EndOfTest:
        pass
    return [(track, pytest.approx(seconds, abs=0.1)) for track, seconds in played]


class EndOfTest(Exception):
    pass


@pytest.fixture
def tones(make_tone):
    return [Track(id, id, make_tone(f"{id}.wav", 3), 3) for id in "ab"]


def test_mixer_without_fade_joins_end_to_end(tones):
    a, b = tones
    assert play(DjMixer(0), [a, b, None]) == [(a, 3), (b, 3), (None, 1)]


def test_mixer_overlaps_tracks_and_switches_title_halfway(tones):
    a, b = tones
    assert play(DjMixer(1), [a, b, None]) == [(a, 2.5), (b, 2.5), (None, 1)]


def test_mixer_shortens_fades_for_short_tracks(tones, make_tone):
    a, b = tones
    short = Track("s", "S", make_tone("s.wav", 1), 1)
    # Half a second of overlap at each end of the short track.
    played = play(DjMixer(2), [a, short, b, None])
    assert sum(seconds.expected for _, seconds in played) == pytest.approx(7, abs=0.1)
    assert [track for track, _ in played] == [a, short, b, None]


def test_mixer_plays_last_track_to_its_end_when_next_is_missing(tones, tmp_path):
    a, b = tones
    broken = Track("x", "X", tmp_path / "missing.wav")
    assert play(DjMixer(1), [a, broken, b, None]) == [
        (a, 3), (None, 1), (b, 3), (None, 1),
    ]


def test_crossfade_goes_from_one_to_the_other_without_a_dip():
    rng = np.random.default_rng(1)
    a, b = (rng.normal(0, 0.1, (48_000, 2)).astype("<f4") for _ in range(2))
    mixed = np.frombuffer(crossfade(a.tobytes(), b.tobytes()), "<f4").reshape(-1, 2)
    assert mixed[0] == pytest.approx(a[0])
    assert mixed[-1] == pytest.approx(b[-1], abs=1e-6)
    levels = np.sqrt((mixed.reshape(10, -1) ** 2).mean(axis=1))
    assert levels == pytest.approx(0.1, rel=0.05)


def test_random_section_has_the_right_length_and_varies(tones):
    section = RandomSection(1)
    cues = [section(tones[0]) for _ in range(5)]
    assert len({cue.start for cue in cues}) == 5
    assert all(0 <= cue.start <= 2 and cue.seconds == 1 for cue in cues)
    assert play(DjMixer(0, section), [tones[0], None]) == [(tones[0], 1), (None, 1)]


def test_random_section_plays_short_tracks_whole(tones):
    assert RandomSection(10)(tones[0]) == Cue()


def test_random_section_avoids_silence(tmp_path):
    path = tmp_path / "late.wav"  # nine seconds of silence, then eleven of tone
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=11",
         "-af", "adelay=9000", str(path)],
        check=True,
    )
    random.seed(1)
    starts = [RandomSection(2)(Track("l", "L", path, 20)).start for _ in range(10)]
    # None has a whole second of silence. By chance alone, four or five would.
    assert min(starts) >= 8


def test_titles_appear_when_listeners_hear_them(tones):
    station = Station(DjMixer(0), lambda bpm: None, Hub(1, 1), 192, listener_delay=0.2)
    station._announce(tones[0])
    assert station.now_playing is None
    time.sleep(0.25)
    assert station.now_playing == tones[0]
    station._announce(tones[1])
    assert (station.now_playing, station.history) == (tones[0], [])
    time.sleep(0.25)
    assert (station.now_playing, station.history) == (tones[1], [tones[0]])


def test_hub_gives_new_listeners_recent_audio():
    hub = Hub(burst_bytes=4, max_lag_bytes=100)
    for chunk in (b"aa", b"bb", b"cc"):
        hub.publish(chunk)
    stream = hub.listen()
    assert [next(stream), next(stream)] == [b"bb", b"cc"]
    hub.publish(b"dd")
    assert next(stream) == b"dd"
    stream.close()
    assert hub.listener_count == 0


def test_hub_drops_listeners_that_fall_behind():
    hub = Hub(burst_bytes=1, max_lag_bytes=3)
    hub.publish(b"aa")
    stream = hub.listen()
    next(stream)
    for _ in range(5):
        hub.publish(b"bb")
    assert hub.listener_count == 0
    assert list(stream) == [b"bb", b"bb"]


def test_listeners_over_the_limit_are_turned_away():
    server = WebServer(("127.0.0.1", 0), Hub(1, 1), lambda: {}, max_listeners=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with pytest.raises(urllib.error.HTTPError, match="503"):
        urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/stream.mp3", timeout=5)
    server.shutdown()
    server.server_close()


def test_stream_over_http_is_playable_mp3(make_tone, tmp_path):
    track = Track("a", "A", make_tone(seconds=1))
    hub = Hub(24_000, 720_000)
    station = Station(DjMixer(0.2), lambda bpm: track, hub, bitrate_kbps=192)
    server = WebServer(("127.0.0.1", 0), hub, lambda: {})
    stop = threading.Event()
    on_air = threading.Thread(target=station.run, args=(stop,))
    on_air.start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/stream.mp3"
        with urllib.request.urlopen(url, timeout=10) as response:
            assert response.headers["Content-Type"] == "audio/mpeg"
            audio = response.read(48_000)  # two seconds, so across a track change
        assert station.now_playing == track
    finally:
        stop.set()
        on_air.join(10)
        hub.close()
        server.shutdown()
        server.server_close()
    assert not on_air.is_alive()
    sample = tmp_path / "sample.mp3"
    sample.write_bytes(audio)
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,sample_rate",
         "-of", "csv=p=0", str(sample)],
        capture_output=True, text=True, check=True,
    )
    assert probe.stdout.strip() == "mp3,48000"
