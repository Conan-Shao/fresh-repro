"""freshrepro.pytest_plugin：异常落在仓库的哪个文件里。"""

from pathlib import Path

from freshrepro.pytest_plugin import _crash, _is_subtest, _subtest_failure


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


# --- pytest 9 的子测试：报告里只有渲染好的 longrepr ----------------------------------


class _Loc:
    def __init__(self, path):
        self.path = path


class _Entry:
    def __init__(self, path):
        self.reprfileloc = _Loc(path)


class _Crash:
    def __init__(self, message):
        self.message = message


class _Traceback:
    def __init__(self, paths):
        self.reprentries = [_Entry(p) for p in paths]


class _Longrepr:
    def __init__(self, message, paths):
        self.reprcrash = _Crash(message)
        self.chain = [(_Traceback(paths), None, None)]


class SubtestReport:
    def __init__(self, message, paths, outcome="failed"):
        self.longrepr = _Longrepr(message, paths)
        self.outcome = outcome
        self.failed = outcome == "failed"


def test_subtest_failure_type_and_crash(tmp_path):
    report = SubtestReport("AssertionError: 2 != 1\nmore", ["tests/test_a.py", "src/pkg/m.py"])
    assert _subtest_failure(report, tmp_path) == ("AssertionError", "src/pkg/m.py", False)


def test_subtest_failure_dotted_exception_name(tmp_path):
    report = SubtestReport("sqlglot.errors.ParseError: Invalid expression", ["tests/t.py"])
    assert _subtest_failure(report, tmp_path) == ("ParseError", "tests/t.py", False)


def test_subtest_failure_outside_the_repository_and_absolute_paths(tmp_path):
    inside = tmp_path / "tests/t.py"
    report = SubtestReport("NameError: name 'x' is not defined", [str(inside), "/usr/lib/x.py"])
    assert _subtest_failure(report, tmp_path) == ("NameError", "tests/t.py", False)


def test_subtest_failure_timeout_and_unknown_message(tmp_path):
    timeout = SubtestReport("Failed: Timeout (>5.0s) from pytest-timeout.", ["tests/t.py"])
    assert _subtest_failure(timeout, tmp_path) == ("Failed", "tests/t.py", True)
    odd = SubtestReport("something went wrong", [])
    assert _subtest_failure(odd, tmp_path) == (None, None, False)


def test_only_subtest_reports_are_recognised():
    assert _is_subtest(SubtestReport("AssertionError", []))

    class TestReport:
        pass

    assert not _is_subtest(TestReport())
