"""scripts/dsh_sdk_run.py：用 DSH 的 Python SDK 跑一次 minimal 预设。

真的跑要 DSH 和 DeepSeek API，只在云主机上做（docs/1.2-dsh.md）。这里用一个假的
deepseek_harness 包，核对脚本传给 SDK 的参数、读提示、输出和退出码。
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import write

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "dsh_sdk_run.py"

FAKE = """
import json, os

class _Result:
    session_id = "session-1"
    final_response = "done"
    def __init__(self, reason):
        self.finish_reason = reason

class DeepSeekHarness:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
    def __enter__(self):
        return self
    def __exit__(self, *exc):
        return False
    def run(self, prompt):
        with open(os.environ["FAKE_LOG"], "w") as f:
            json.dump({"kwargs": self.kwargs, "prompt": prompt}, f)
        return _Result(os.environ["FAKE_REASON"] or None)
"""


@pytest.fixture
def fake(tmp_path):
    write(tmp_path / "fake", {"deepseek_harness/__init__.py": FAKE})
    return tmp_path


def _run(fake, args, prompt="Fix the bug.\n", reason="completed"):
    env = {
        **os.environ,
        "PYTHONPATH": str(fake / "fake"),
        "FAKE_LOG": str(fake / "log.json"),
        "FAKE_REASON": reason,
    }
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        input=prompt,
        capture_output=True,
        text=True,
        env=env,
        cwd=fake,
    )


ARGS = ["--dsh-bin", "/usr/bin/dsh", "--dsh-home", "/dsh/minimal", "--cwd", "/work"]


def test_passes_profile_patches_and_model(fake):
    done = _run(fake, [*ARGS, "--patch", "a.patch.yml", "--patch", "b.patch.yml"])
    assert done.returncode == 0, done.stderr
    log = json.loads((fake / "log.json").read_text())
    assert log["prompt"] == "Fix the bug.\n"
    assert log["kwargs"] == {
        "provider": "deepseek-official",
        "model": "deepseek-flash",
        "profile": "sdk-minimal",
        "patches": ["a.patch.yml", "b.patch.yml"],
        "dsh_bin": "/usr/bin/dsh",
        "dsh_home": "/dsh/minimal",
        "cwd": "/work",
    }
    assert json.loads(done.stdout) == {
        "session_id": "session-1",
        "finish_reason": "completed",
        "final_response": "done",
    }


@pytest.mark.parametrize("reason", ["aborted", "error", ""])
def test_exit_code_is_one_unless_completed(fake, reason):
    done = _run(fake, ARGS, reason=reason)
    assert done.returncode == 1
    assert json.loads(done.stdout)["finish_reason"] == (reason or None)


def test_empty_prompt_is_rejected(fake):
    done = _run(fake, ARGS, prompt=" \n")
    assert done.returncode == 2 and "prompt" in done.stderr
    assert not (fake / "log.json").exists()


def test_required_arguments(fake):
    assert _run(fake, ["--dsh-home", "/dsh"]).returncode == 2
    assert _run(fake, ["--dsh-bin", "/usr/bin/dsh"]).returncode == 2
