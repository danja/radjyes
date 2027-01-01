import subprocess

import pytest

from radjyes.library import Library


@pytest.fixture
def library(tmp_path):
    library = Library(tmp_path / "data")
    yield library
    library.close()


@pytest.fixture
def make_tone(tmp_path):
    def make(name="tone.opus", seconds=0.5):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi",
             "-i", f"sine=frequency=440:duration={seconds}", str(path)],
            check=True,
        )
        return path

    return make
