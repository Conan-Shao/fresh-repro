"""freshrepro.executor：本机执行器。"""

import asyncio
import os

import pytest

from freshrepro.executor import LocalExecutor


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # 僵尸进程也算死了
    with open(f"/proc/{pid}/stat") as fh:
        return fh.read().split()[2] != "Z"


def test_run_read_write(tmp_path):
    ex = LocalExecutor(tmp_path / "w", tmp_path / "s")
    (tmp_path / "w").mkdir()

    async def go():
        await ex.write("a/b.txt", b"hi")
        done = await ex.run(["cat", "a/b.txt"])
        return done, await ex.read("a/b.txt"), await ex.read("missing")

    done, data, missing = asyncio.run(go())
    assert done.returncode == 0 and done.stdout == "hi"
    assert data == b"hi" and missing is None


def test_timeout_kills_the_process(tmp_path):
    (tmp_path / "w").mkdir()
    ex = LocalExecutor(tmp_path / "w", tmp_path / "s")
    with pytest.raises(TimeoutError):
        asyncio.run(ex.run(["sleep", "30"], timeout=0.2))


def test_cancellation_kills_the_process(tmp_path):
    # 一次判分被取消（别的题出错、Ctrl-C）时，子进程不能留下来，否则 asyncio.run 收尾时会一直等
    (tmp_path / "w").mkdir()
    ex = LocalExecutor(tmp_path / "w", tmp_path / "s")
    pid_file = tmp_path / "pid"

    async def go():
        task = asyncio.create_task(ex.run(["sh", "-c", f"echo $$ > {pid_file}; exec sleep 30"]))
        while not pid_file.exists() or not pid_file.read_text().strip():
            await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(asyncio.wait_for(go(), 10))
    assert not _alive(int(pid_file.read_text()))
