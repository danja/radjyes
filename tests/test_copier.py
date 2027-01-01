from radjyes.copier import Copier


def test_copies_what_is_new_and_deletes_nothing(tmp_path, monkeypatch):
    source, destination = tmp_path / "source", tmp_path / "deep" / "destination"
    source.mkdir()
    (source / "a.opus").write_text("a")
    (source / ".a.json.partial").write_text("unfinished")
    copier = Copier(source, str(destination))
    assert copier.copy_new()
    assert [f.name for f in destination.iterdir()] == ["a.opus"]

    (source / "a.opus").rename(source / "b.opus")
    assert copier.copy_new()
    assert {f.name for f in destination.iterdir()} == {"a.opus", "b.opus"}

    # With nothing new, it doesn't even connect.
    monkeypatch.setattr("subprocess.run", None)
    assert copier.copy_new()


def test_failure_is_tried_again(tmp_path):
    source, blocked = tmp_path / "source", tmp_path / "blocked"
    source.mkdir()
    (source / "a.opus").write_text("a")
    blocked.write_text("a file in the way")
    copier = Copier(source, str(blocked / "tracks"))
    assert not copier.copy_new()
    blocked.unlink()
    assert copier.copy_new()
    assert (blocked / "tracks" / "a.opus").exists()
