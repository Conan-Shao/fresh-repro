"""测试用的小仓库：按文件内容建 git 仓库，用 git diff 生成补丁。"""

import os
import subprocess
from pathlib import Path

import pytest

GIT_ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}

PYPROJECT = """\
[project]
name = "calc"
version = "0.1.0"

[tool.pytest.ini_options]
pythonpath = ["src"]
testpaths = ["tests"]
"""


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, env=GIT_ENV, check=True, capture_output=True, text=True
    ).stdout


def write(root: Path, files: dict[str, str | None]) -> None:
    """写文件；值为 None 的删掉。"""
    for name, text in files.items():
        path = root / name
        if text is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


class Repo:
    """一个 git 仓库：base 提交，加上按需生成的补丁。"""

    def __init__(self, root: Path, files: dict[str, str]):
        self.root = root
        root.mkdir(parents=True)
        write(root, {"pyproject.toml": PYPROJECT, **files})
        git(root, "init", "-q", "-b", "main")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "base")
        self.base = git(root, "rev-parse", "HEAD").strip()

    def patch(self, files: dict[str, str | None]) -> str:
        """files 相对 base 的补丁。仓库本身回到 base。"""
        write(self.root, files)
        git(self.root, "add", "-A")
        diff = git(self.root, "diff", "--cached", "--no-color", "--binary", "--no-ext-diff")
        git(self.root, "reset", "-q", "--hard", self.base)
        git(self.root, "clean", "-qfdx")
        return diff


@pytest.fixture
def make_repo(tmp_path):
    counter = iter(range(1000))

    def make(files: dict[str, str]) -> Repo:
        return Repo(tmp_path / f"repo{next(counter)}", files)

    return make
