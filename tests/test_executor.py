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


# --- DockerExecutor：用一个假的 docker 命令在本机执行，查传给 docker 的参数 -----------------


def _docker_ex(tmp_path, docker, **kwargs):
    from freshrepro.executor import DockerExecutor

    (tmp_path / "w").mkdir(exist_ok=True)
    return DockerExecutor(
        "fake-container-id", workdir=str(tmp_path / "w"), scratch=str(tmp_path / "s"),
        docker=docker, **kwargs,
    )  # fmt: skip


def test_docker_run_read_write(tmp_path, fake_docker):
    docker, calls = fake_docker
    ex = _docker_ex(
        tmp_path, docker, python="/opt/env/bin/python", env={"PATH": os.environ["PATH"]}
    )

    async def go():
        await ex.write("a/b.txt", b"hi\x00there")  # 二进制原样写进去
        done = await ex.run(["cat", "a/b.txt"], env={"X": "1"})
        shown = await ex.run(["sh", "-c", 'printf "%s" "$X"'], env={"X": "two"})
        return done, shown, await ex.read("a/b.txt"), await ex.read("missing")

    done, shown, data, missing = asyncio.run(go())
    assert done.returncode == 0 and done.stdout == "hi\x00there"
    assert shown.stdout == "two"
    assert data == b"hi\x00there" and missing is None
    assert (tmp_path / "w" / "a" / "b.txt").read_bytes() == b"hi\x00there"
    assert ex.python == "/opt/env/bin/python" and ex.workdir == str(tmp_path / "w")
    # 每个命令都在 workdir 里执行，带上执行器的环境变量和这次的环境变量
    execs = [c for c in calls() if c[0] == "exec"]
    assert all(c[c.index("-w") + 1] == str(tmp_path / "w") for c in execs)
    run_cat = next(c for c in execs if "cat" in c and "a/b.txt" in c)
    assert f"PATH={os.environ['PATH']}" in run_cat and "X=1" in run_cat


def test_docker_paths_outside_the_workdir(tmp_path, fake_docker):
    docker, _ = fake_docker
    ex = _docker_ex(tmp_path, docker)
    target = tmp_path / "s" / "deep" / "x.txt"

    async def go():
        await ex.write(str(target), b"abs")
        return await ex.read(str(target))

    assert asyncio.run(go()) == b"abs" and target.read_bytes() == b"abs"


def test_docker_read_of_a_directory_is_none(tmp_path, fake_docker):
    docker, _ = fake_docker
    ex = _docker_ex(tmp_path, docker)
    (tmp_path / "w" / "d").mkdir()
    assert asyncio.run(ex.read("d")) is None


def test_docker_timeout_stops_the_command_in_the_container(tmp_path, fake_docker):
    docker, calls = fake_docker
    ex = _docker_ex(tmp_path, docker)
    with pytest.raises(TimeoutError):
        asyncio.run(ex.run(["sleep", "30"], timeout=1))
    # 超时交给容器里的 timeout 命令：只杀本机的 docker exec，容器里的进程还会接着跑
    (sleep,) = [c for c in calls() if "sleep" in c]
    assert sleep[sleep.index("fake-container-id") + 1] == "timeout"


def test_docker_failure_is_not_a_missing_file(tmp_path, fake_docker):
    docker, _ = fake_docker
    from freshrepro.executor import DockerExecutor

    ex = DockerExecutor(
        "other-container", workdir=str(tmp_path), scratch=str(tmp_path), docker=docker
    )
    # 假 docker 不认这个容器，exec 失败：读文件要报错，不能当成文件不存在
    with pytest.raises(RuntimeError, match="docker exec"):
        asyncio.run(ex.read("x"))
    with pytest.raises(RuntimeError, match="docker exec"):
        asyncio.run(ex.write("x", b""))


def test_docker_container_is_started_and_removed(tmp_path, fake_docker):
    from freshrepro.executor import docker_container

    docker, calls = fake_docker

    async def go():
        async with docker_container("img:latest", docker=docker) as container:
            assert container == "fake-container-id"
            raise RuntimeError("grading failed")

    with pytest.raises(RuntimeError, match="grading failed"):
        asyncio.run(go())
    run, rm = calls()
    assert run[:2] == ["run", "-d"] and "img:latest" in run
    assert rm == ["rm", "-f", "fake-container-id"]  # 出错也要删掉


def test_docker_killed_command_is_not_a_timeout(tmp_path, fake_docker):
    # 退出码 137 也可能是被 OOM 杀掉的：没到时间就不算超时
    docker, _ = fake_docker
    ex = _docker_ex(tmp_path, docker)
    done = asyncio.run(ex.run(["sh", "-c", "kill -KILL $$"], timeout=30))
    assert done.returncode == 137


# --- docker 命令卡住：判分不能一直占着一个样本的位置 ---------------------------------------


@pytest.fixture
def hung_docker(tmp_path, monkeypatch):
    """一个永远不返回的 docker 命令（守护进程卡住）；等待的上限调到 0.3 秒。"""
    from freshrepro import executor

    monkeypatch.setattr(executor, "DOCKER_CLI_TIMEOUT", 0.3)
    path = tmp_path / "hung-docker"
    path.write_text("#!/bin/sh\nexec sleep 30\n")
    path.chmod(0o755)
    return str(path)


def test_docker_read_and_write_give_up_when_docker_hangs(tmp_path, hung_docker):
    # 以前读写文件不限时：docker 卡住时这个样本一直不结束，--max-samples 的一个位置就没了。
    # 超时抛 RuntimeError：判分环境出错，记基础设施错误（决定 G1）
    ex = _docker_ex(tmp_path, hung_docker)
    with pytest.raises(RuntimeError, match="reading x.*did not answer"):
        asyncio.run(asyncio.wait_for(ex.read("x"), 10))
    with pytest.raises(RuntimeError, match="writing x.*did not answer"):
        asyncio.run(asyncio.wait_for(ex.write("x", b"data"), 10))


def test_docker_container_gives_up_when_docker_run_hangs(hung_docker):
    from freshrepro.executor import docker_container

    async def go():
        async with docker_container("img:latest", docker=hung_docker):
            raise AssertionError("never started")

    with pytest.raises(RuntimeError, match="docker run img:latest.*did not answer"):
        asyncio.run(asyncio.wait_for(go(), 10))


def test_a_hung_docker_rm_does_not_spoil_the_grade(tmp_path, monkeypatch):
    # 判完分删容器时 docker 卡住：等到上限就不等了，和删不掉一样不管，判分结果照样交出去
    from freshrepro import executor

    monkeypatch.setattr(executor, "DOCKER_CLI_TIMEOUT", 0.3)
    fake = tmp_path / "docker"
    fake.write_text('#!/bin/sh\nif [ "$1" = run ]; then echo cid; exit 0; fi\nexec sleep 30\n')
    fake.chmod(0o755)

    async def go():
        async with executor.docker_container("img:latest", docker=str(fake)) as container:
            return f"graded in {container}"

    assert asyncio.run(asyncio.wait_for(go(), 10)) == "graded in cid"
