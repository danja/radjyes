"""Everything that talks to YouTube, by running yt-dlp as a subprocess."""

import json
import subprocess
import sys
from pathlib import Path

from radjyes.models import Video


class YouTubeError(Exception):
    pass


class YouTubeChannel:
    def __init__(self, url: str, tabs: tuple[str, ...]):
        self._url = url.rstrip("/")
        self._tabs = tabs

    def list_videos(self) -> list[Video]:
        videos: dict[str, Video] = {}
        for tab in self._tabs:
            output = self._run(
                ["--flat-playlist", "--dump-json", f"{self._url}/{tab}"], timeout=300
            )
            for line in output.splitlines():
                info = json.loads(line)
                videos[info["id"]] = Video(info["id"], info.get("title") or info["id"])
        if not videos:
            raise YouTubeError(f"no videos found at {self._url}")
        return list(videos.values())

    def download_audio(self, video: Video, directory: Path) -> Path:
        """Download the best audio as published, without re-encoding it.

        Extraction only moves it to an audio container, such as .opus or .m4a.
        """
        directory.mkdir(parents=True, exist_ok=True)
        output = self._run(
            [
                "--format", "bestaudio/best",
                "--extract-audio", "--audio-format", "best",
                "--no-playlist",
                "--no-simulate",
                "--print", "after_move:filepath",
                "--output", str(directory / "%(id)s.%(ext)s"),
                video.url,
            ],
            timeout=1800,
        )
        lines = output.strip().splitlines()
        if not lines or not Path(lines[-1]).is_file():
            raise YouTubeError(f"yt-dlp produced no file for {video.id}")
        return Path(lines[-1])

    def _run(self, args: list[str], timeout: float) -> str:
        command = [
            sys.executable, "-m", "yt_dlp",
            "--ignore-config", "--no-warnings", "--no-progress",
            *args,
        ]
        try:
            result = subprocess.run(
                command, capture_output=True, text=True, timeout=timeout,
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired as e:
            raise YouTubeError(f"yt-dlp timed out after {timeout:.0f}s") from e
        if result.returncode != 0:
            message = result.stderr.strip().splitlines()
            raise YouTubeError(message[-1] if message else "yt-dlp failed")
        return result.stdout
