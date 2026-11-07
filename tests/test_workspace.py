"""freshrepro.workspace：本机工作区和玩具题的提交号。"""

from pathlib import Path

from conftest import TOY_BASE, write

from freshrepro.workspace import snapshot, toy_commits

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
