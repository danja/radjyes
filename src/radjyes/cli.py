"""Command line entry point. This is where the parts are wired together."""

import argparse
import logging
import signal
import threading
from pathlib import Path

from radjyes.beats import find_beats
from radjyes.checks import Check, HasAudio, Rejected
from radjyes.config import Config, load_config
from radjyes.copier import Copier
from radjyes.fetcher import Fetcher
from radjyes.hub import Hub
from radjyes.library import Library
from radjyes.loudness import measure_loudness
from radjyes.mixer import DjMixer
from radjyes.models import Analysis, Track
from radjyes.music import IsMusic
from radjyes.popularity import ClickCounter, boosts
from radjyes.programme import BLEND_SECONDS, EFFECT_SECONDS, Programme
from radjyes.selector import RandomSelector
from radjyes.station import Station
from radjyes.web import WebServer
from radjyes.youtube import YouTubeChannel

log = logging.getLogger(__name__)

BURST_SECONDS = 4
MAX_LAG_SECONDS = 30


def main() -> None:
    parser = argparse.ArgumentParser(prog="radjyes", description="Radio @djayers")
    parser.add_argument("--config", type=Path, default=Path("radjyes.toml"))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run", help="run the station")
    commands.add_parser("gather", help="keep downloading tracks, without playing them")
    fetch = commands.add_parser("fetch", help="download some random tracks and exit")
    fetch.add_argument("count", type=int, nargs="?", default=1)
    commands.add_parser("copy", help="copy the library to the machine set in copy_to")
    commands.add_parser("recheck", help="check the library again, deleting what fails")
    commands.add_parser("rejected", help="list the videos that failed a check")
    commands.add_parser("clicks", help="list the tracks whose links have been clicked")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        config = load_config(args.config)
    except (OSError, ValueError, TypeError) as e:
        parser.error(f"cannot use config: {e}")

    library = Library(config.data_dir)
    library.forgive(config.accept)
    fetcher = make_fetcher(config, library)
    if args.command == "fetch":
        for _ in range(args.count):
            fetcher.fetch_one()
        fetcher.analyse_new()
        log.info("library has %d tracks", library.count())
    elif args.command == "gather":
        if not config.fetch_interval_minutes:
            parser.error("fetch_interval_minutes is 0")
        gather(fetcher)
    elif args.command == "copy":
        if not config.copy_to:
            parser.error("copy_to is not set")
        if not Copier(library.tracks_dir, config.copy_to).copy_new():
            parser.exit(1)
    elif args.command == "recheck":
        recheck(library, make_checks(config))
    elif args.command == "rejected":
        for video, reason in library.rejected():
            print(f"{video.url}  {video.title}: {reason}")
    elif args.command == "clicks":
        list_clicks(config, library)
    else:
        run_station(config, library, fetcher)


def make_checks(config: Config) -> list[Check]:
    checks: list[Check] = [HasAudio()]
    if config.min_music:
        checks.append(IsMusic(config.data_dir / "models", config.min_music, config.accept))
    return checks


def recheck(library: Library, checks: list[Check]) -> None:
    for track in library.tracks():
        try:
            for check in checks:
                check.check(track)
            log.info("ok: %s", track.title)
        except Rejected as e:
            log.info("removed: %s: %s", track.title, e)
            library.remove(track, str(e))


def analyse(path: Path) -> Analysis:
    return Analysis(find_beats(path), measure_loudness(path))


def make_fetcher(config: Config, library: Library) -> Fetcher:
    copy_new = lambda: None
    if config.copy_to:
        copy_new = Copier(library.tracks_dir, config.copy_to).copy_new
    return Fetcher(
        YouTubeChannel(config.channel, config.tabs),
        library,
        make_checks(config),
        analyse,
        copy_new,
        interval_seconds=config.fetch_interval_minutes * 60,
        starter_tracks=config.starter_tracks,
        catalogue_refresh_seconds=config.catalogue_refresh_hours * 3600,
        retry_failed_seconds=config.retry_failed_hours * 3600,
    )


def make_programme(config: Config, library: Library) -> Programme:
    return Programme(
        RandomSelector(library, config.max_tempo_change_percent / 100, config.click_boost),
        config.crossfade_seconds,
        config.piece_seconds,
        config.treated_pieces,
        config.layered_pieces,
        config.transition_effects,
    )


def make_mixer(config: Config) -> DjMixer:
    return DjMixer(
        max(config.crossfade_seconds, BLEND_SECONDS, *EFFECT_SECONDS),
        config.max_tempo_change_percent / 100,
        config.target_loudness or None,
    )


def run_station(config: Config, library: Library, fetcher: Fetcher) -> None:
    stream_rate = config.bitrate_kbps * 1000 // 8
    hub = Hub(stream_rate * BURST_SECONDS, stream_rate * MAX_LAG_SECONDS)
    station = Station(
        make_mixer(config),
        make_programme(config, library).next_cue,
        hub,
        config.bitrate_kbps,
        listener_delay=BURST_SECONDS,
    )

    def status() -> dict:
        return {
            "now_playing": describe(station.now_playing),
            "history": [describe(track) for track in station.history],
            "library_size": library.count(),
            "listeners": hub.listener_count,
        }

    server = WebServer(
        (config.host, config.port), hub, status, config.max_listeners,
        ClickCounter(library, station).click,
    )
    stop = stop_signal()
    on_air = threading.Thread(target=station.run, args=(stop,))
    on_air.start()
    # Daemons: a download in progress or an idle listener shouldn't delay exit.
    if config.fetch_interval_minutes:
        threading.Thread(target=fetcher.run, args=(stop,), daemon=True).start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log.info("on air at http://%s:%d/", config.host, config.port)

    stop.wait()
    log.info("going off air")
    on_air.join()
    hub.close()
    server.shutdown()


def list_clicks(config: Config, library: Library) -> None:
    counts = library.play_and_click_counts()
    boost = boosts(counts, config.click_boost)
    print("clicks  plays  boost")
    for track in sorted(library.tracks(), key=lambda t: counts[t.id][1], reverse=True):
        plays, clicks = counts[track.id]
        if clicks:
            print(f"{clicks:6} {plays:6}  x{boost[track.id]:.1f}  {track.title}")


def gather(fetcher: Fetcher) -> None:
    stop = stop_signal()
    # A daemon, so that a download in progress doesn't delay exit.
    threading.Thread(target=fetcher.run, args=(stop,), daemon=True).start()
    stop.wait()


def stop_signal() -> threading.Event:
    """Set when it is time to exit."""
    stop = threading.Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: stop.set())
    return stop


def describe(track: Track | None) -> dict | None:
    if track is None:
        return None
    return {"id": track.id, "title": track.title, "url": track.url, "duration": track.duration}
