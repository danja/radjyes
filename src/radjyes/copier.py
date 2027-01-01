"""Copies finished tracks to another machine, which can then play them by itself."""

import logging
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)

SSH = "ssh -o BatchMode=yes -o ConnectTimeout=15"


class Copier:
    """Connects only when there is something new. Never deletes anything."""

    def __init__(self, tracks_dir: Path, destination: str):
        """destination: as for rsync, such as `server:radjyes/data/tracks`."""
        self._tracks_dir = tracks_dir
        self._destination = destination.rstrip("/") + "/"
        self._copied: set[tuple[str, int]] = set()

    def copy_new(self) -> bool:
        """Bring the destination up to date. False if that didn't work."""
        files = {
            (path.name, path.stat().st_mtime_ns)
            for path in self._tracks_dir.iterdir()
            if not path.name.startswith(".")
        }
        if files == self._copied:
            return True
        command = [
            "rsync", "--recursive", "--times", "--mkpath", "--exclude=.*",
            "--timeout=60", f"--rsh={SSH}", f"{self._tracks_dir}/", self._destination,
        ]
        result = subprocess.run(
            command, capture_output=True, text=True, stdin=subprocess.DEVNULL
        )
        if result.returncode != 0:
            message = result.stderr.strip().splitlines()
            log.warning(
                "could not copy to %s, will try again later: %s",
                self._destination, message[0] if message else "rsync failed",
            )
            return False
        self._copied = files
        log.info("%s is up to date", self._destination)
        return True
