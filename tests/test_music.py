from pathlib import Path

import pytest

from radjyes import music
from radjyes.checks import Rejected
from radjyes.models import Track


def check(monkeypatch, score, **options):
    monkeypatch.setattr(music, "model_path", lambda directory: directory)
    monkeypatch.setattr(music, "music_score", lambda path, model: score)
    music.IsMusic(Path("models"), 0.25, **options).check(Track("a", "A", Path("a.opus")))


def test_rejects_low_scores_only(monkeypatch):
    check(monkeypatch, 0.3)
    with pytest.raises(Rejected, match="0.11"):
        check(monkeypatch, 0.11)


def test_accepted_videos_are_let_through(monkeypatch):
    check(monkeypatch, 0.0, accept=("a",))


def test_wrong_model_file_is_refused(monkeypatch, tmp_path):
    wrong = tmp_path / "wrong"
    wrong.write_bytes(b"something else")
    monkeypatch.setattr(music, "MODEL_URL", wrong.as_uri())
    with pytest.raises(RuntimeError):
        music.model_path(tmp_path / "models")
    assert not (tmp_path / "models").exists()
