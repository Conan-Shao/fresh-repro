"""freshrepro.pytest_plugin：异常落在仓库的哪个文件里。"""

from pathlib import Path

from freshrepro.pytest_plugin import _crash


class Entry:
    def __init__(self, path):
        self.path = path


class ExcInfo:
    def __init__(self, *paths):
        self.traceback = [Entry(p) for p in paths]


def test_innermost_frame_inside_the_repository(tmp_path):
    info = ExcInfo(
        tmp_path / "tests/test_a.py",
        tmp_path / "src/pkg/mod.py",
        "/usr/lib/python3.12/json/decoder.py",
    )
    assert _crash(info, tmp_path) == "src/pkg/mod.py"


def test_frozen_import_frames_are_skipped(tmp_path):
    info = ExcInfo(tmp_path / "tests/test_a.py", "<frozen importlib._bootstrap>")
    assert _crash(info, tmp_path) == "tests/test_a.py"


def test_a_virtualenv_inside_the_repository_is_not_the_repository(tmp_path):
    venv = tmp_path / ".venv/lib/python3.12/site-packages/pkg/x.py"
    info = ExcInfo(tmp_path / "tests/test_a.py", venv)
    assert _crash(info, tmp_path) == "tests/test_a.py"
    site = tmp_path / "env/lib/python3.12/site-packages/pkg/x.py"
    assert _crash(ExcInfo(tmp_path / "tests/test_a.py", site), tmp_path) == "tests/test_a.py"


def test_nothing_inside_the_repository(tmp_path):
    assert _crash(ExcInfo("/usr/lib/python3.12/json/decoder.py"), tmp_path) is None
    assert _crash(ExcInfo(Path("/elsewhere/x.py")), tmp_path) is None
