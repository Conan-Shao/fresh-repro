"""freshrepro.workspace：本机工作区和玩具题的提交号。"""

from pathlib import Path

from conftest import TOY_BASE, write

from freshrepro.workspace import snapshot, snapshot_files, toy_commits

ROOT = Path(__file__).resolve().parent.parent


def test_snapshot_commit_is_deterministic(tmp_path):
    write(tmp_path / "repo", TOY_BASE)
    (tmp_path / "repo/src/calc/__pycache__").mkdir()
    (tmp_path / "repo/src/calc/__pycache__/ops.cpython-312.pyc").write_bytes(b"\0")
    first = snapshot(tmp_path / "repo", tmp_path / "w1")
    assert first == snapshot(tmp_path / "repo", tmp_path / "w2")
    assert len(first) == 40
    assert not (tmp_path / "w1/src/calc/__pycache__").exists()
    (tmp_path / "repo/src/calc/ops.py").write_text("def half(n):\n    return n >> 1\n")
    assert snapshot(tmp_path / "repo", tmp_path / "w3") != first


def test_snapshot_ignores_user_git_config(tmp_path, monkeypatch):
    write(tmp_path / "repo", TOY_BASE)
    expected = snapshot(tmp_path / "repo", tmp_path / "w1")
    config = tmp_path / "gitconfig"
    config.write_text(
        "[user]\n\tname = someone\n\temail = someone@example.invalid\n[core]\n\tautocrlf = true\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    assert snapshot(tmp_path / "repo", tmp_path / "w2") == expected


def test_toy_commits_match_the_toy_tasks():
    import yaml

    for task in sorted((ROOT / "tasks").glob("toy-*")):
        data = yaml.safe_load((task / "task.yaml").read_text())
        base, fix = toy_commits(task / "repo", task / "reference_test.patch", task / "fix.patch")
        assert base.startswith(data["base_commit"]) and fix.startswith(data["fix_commit"])


def test_snapshot_files_are_what_snapshot_copies(tmp_path):
    write(tmp_path / "repo", {**TOY_BASE, "data/blob.bin": "x"})
    (tmp_path / "repo/data/blob.bin").write_bytes(b"\xff\x00")
    for junk in ("src/calc/__pycache__/ops.cpython-312.pyc", ".pytest_cache/v/x", "a.egg-info/PKG"):
        (tmp_path / "repo" / junk).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "repo" / junk).write_bytes(b"junk")
    (tmp_path / "repo/src/calc/stale.pyc").write_bytes(b"junk")
    files = snapshot_files(tmp_path / "repo")
    snapshot(tmp_path / "repo", tmp_path / "work")
    copied = {
        p.relative_to(tmp_path / "work").as_posix(): p.read_bytes()
        for p in (tmp_path / "work").rglob("*")
        if p.is_file() and ".git" not in p.relative_to(tmp_path / "work").parts
    }
    assert files == copied
    assert files["data/blob.bin"] == b"\xff\x00"
    assert "src/calc/stale.pyc" not in files


def test_snapshot_files_only_copies_plain_files(tmp_path):
    import os

    import pytest

    from freshrepro.workspace import WorkspaceError

    write(tmp_path / "repo", TOY_BASE)
    (tmp_path / "repo/run.sh").write_text("#!/bin/sh\n")
    os.chmod(tmp_path / "repo/run.sh", 0o755)
    (tmp_path / "repo/link.py").symlink_to("src/calc/ops.py")
    with pytest.raises(WorkspaceError) as info:
        snapshot_files(tmp_path / "repo")
    assert "run.sh is executable" in str(info.value) and "link.py is a symlink" in str(info.value)
