"""Station settings, read from a TOML file."""

import tomllib
from dataclasses import dataclass, fields
from pathlib import Path


@dataclass(frozen=True)
class Config:
    channel: str = "https://www.youtube.com/@djayers"
    tabs: tuple[str, ...] = ("videos",)
    data_dir: Path = Path("data")

    fetch_interval_minutes: float = 15  # 0 never downloads anything
    starter_tracks: int = 5
    catalogue_refresh_hours: float = 6
    retry_failed_hours: float = 24

    copy_to: str = ""  # where to, as for rsync

    min_music: float = 0.12
    accept: tuple[str, ...] = ()

    crossfade_seconds: float = 4
    piece_seconds: tuple[float, float] = (3, 180)  # shortest and longest
    treated_pieces: float = 0  # how many, from 0 to 1
    layered_pieces: float = 0
    transition_effects: float = 0
    click_boost: float = 4  # how much likelier clicks can make a track. 1 ignores them
    target_loudness: float = -18  # in LUFS. 0 leaves tracks as they are
    max_tempo_change_percent: float = 6  # 0 turns beat matching off

    host: str = "127.0.0.1"
    port: int = 8090
    bitrate_kbps: int = 192
    max_listeners: int = 50


def load_config(path: Path) -> Config:
    """Read settings from `path`. Relative directories are relative to the file."""
    with path.open("rb") as f:
        values = tomllib.load(f)
    unknown = values.keys() - {f.name for f in fields(Config)}
    if unknown:
        raise ValueError(f"unknown settings in {path}: {', '.join(sorted(unknown))}")
    low, high = values.get("piece_seconds", Config.piece_seconds)
    if not 0 < low <= high:
        raise ValueError("piece_seconds must be a range above 0, such as [3, 180]")
    for name in ("tabs", "accept", "piece_seconds"):
        if name in values:
            values[name] = tuple(values[name])
    for name in ("crossfade_seconds", "max_tempo_change_percent"):
        if values.get(name, 0) < 0:
            raise ValueError(f"{name} cannot be negative")
    for name in ("treated_pieces", "layered_pieces", "transition_effects"):
        if not 0 <= values.get(name, 0) <= 1:
            raise ValueError(f"{name} must be from 0 to 1")
    if values.get("click_boost", 1) < 1:
        raise ValueError("click_boost cannot be less than 1")
    values["data_dir"] = path.resolve().parent / values.get("data_dir", Config.data_dir)
    return Config(**values)
