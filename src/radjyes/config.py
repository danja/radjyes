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

    min_music: float = 0.25
    accept: tuple[str, ...] = ()

    crossfade_seconds: float = 4
    section_seconds: float = 0  # 0 plays whole tracks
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
    for name in ("tabs", "accept"):
        if name in values:
            values[name] = tuple(values[name])
    for name in ("crossfade_seconds", "section_seconds", "max_tempo_change_percent"):
        if values.get(name, 0) < 0:
            raise ValueError(f"{name} cannot be negative")
    values["data_dir"] = path.resolve().parent / values.get("data_dir", Config.data_dir)
    return Config(**values)
