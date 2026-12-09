"""DSH、OpenCode 的适配器（任务 2.2）：怎么启动、日志怎么解析、退出原因怎么定。

不跑真的 harness：沙箱换成 FakeSandbox，它记下命令，跑 harness 那一步由测试决定往容器里写什么。
会话日志的格式照 DSH、OpenCode 的源码和本地假服务的输出（docs/1.2-dsh.md、1.3-opencode.md）。
"""

import asyncio
import json
import sqlite3
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import DSH_T0
from conftest import dsh_session as session

from freshrepro.agents import AgentConfig, agent_for, harness
from freshrepro.agents import base as agent_base
from freshrepro.agents import dsh as dsh_mod
from freshrepro.agents import opencode as oc_mod
from freshrepro.agents.base import Context
from freshrepro.frozen import load_frozen
from freshrepro.pricing import call_cost
from freshrepro.results import Tokens
from freshrepro.task import load_task

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(__file__).resolve().parent / "data"
T0 = DSH_T0  # 2026-11-08（周日）04:18:40 UTC 的毫秒数：非高峰


def tokens(hit=0, miss=0, out=0) -> Tokens:
    return Tokens(input_cache_hit=hit, input_cache_miss=miss, output=out)


# --- 假沙箱 ---------------------------------------------------------------------------


class Result:
    def __init__(self, code=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = code, stdout, stderr
        self.success = code == 0


class FakeSandbox:
    """只实现适配器用到的 exec、read_file、write_file。

    harness 那条命令（以 timeout 开头）交给 on_run(sb, script, env) 处理：它往 files 里写会话日志，
    返回退出码，或者抛 TimeoutError（Inspect 的兜底超时）。
    """

    def __init__(self, on_run=None, *, key=True):
        self.files: dict[str, bytes] = {}
        self.execs: list[dict] = []
        self.on_run = on_run or (lambda sb, script, env: 0)
        self.key = key

    async def exec(self, cmd, input=None, cwd=None, env=None, timeout=None, timeout_retry=True,
                   **_):  # fmt: skip
        self.execs.append({"cmd": cmd, "cwd": cwd, "env": env or {}, "timeout": timeout,
                           "timeout_retry": timeout_retry})  # fmt: skip
        script = cmd[2]
        if script.startswith("test -n"):
            return Result(0 if self.key else 1)
        if script.startswith("timeout "):
            code = self.on_run(self, script, env or {})
            return Result(code)
        if script == harness.STOP_LEFTOVERS:
            return Result(0)
        if 'find "$1"' in script:
            prefix = cmd[4].rstrip("/") + "/"
            return Result(0, "".join(f"{p}\0" for p in self.files if p.startswith(prefix)))
        raise AssertionError(f"unexpected command {cmd}")

    async def write_file(self, path, contents):
        self.files[path] = contents.encode() if isinstance(contents, str) else bytes(contents)

    async def read_file(self, path, text=True):
        if path not in self.files:
            raise FileNotFoundError(path)
        data = self.files[path]
        return data.decode() if text else data

    def harness_exec(self) -> dict:
        (found,) = [e for e in self.execs if e["cmd"][2].startswith("timeout ")]
        return found


@pytest.fixture
def ctx(make_toy_task, tmp_path):
    def make(trajectories=True, **task_fields) -> Context:
        td = load_task(make_toy_task(**task_fields))
        return Context(
            task=td.task,
            task_dir=td.path,
            prompt="half(3) returns 1\n\nWrite tests.\n",
            workdir="/work",
            trajectory_dir=tmp_path / "traj" / "toy-calc" / "run-1" if trajectories else None,
        )

    return make


def ran(code=0, *, timed_out=False, stderr=b"", seconds=5.0) -> harness.Ran:
    return harness.Ran(
        exit_code=code, timed_out=timed_out, seconds=seconds, limit=600, stdout=b"", stderr=stderr
    )


# --- 共用的步骤 ------------------------------------------------------------------------


def test_command_line_limits_and_redirects():
    line = harness.command_line("dsh --json -", limit=600, stdin="/opt/fresh-repro/run/prompt.txt")
    assert line.startswith(f"timeout --kill-after={harness.KILL_AFTER} 600 dsh --json - ")
    assert "< /opt/fresh-repro/run/prompt.txt" in line
    assert f"> {harness.STDOUT}" in line and f"2> {harness.STDERR}" in line
    assert "< /dev/null" in harness.command_line("opencode run", limit=60, stdin=None)


def test_command_line_really_times_out(tmp_path, monkeypatch):
    """在本机用 bash 跑一遍：到时间退出码是 124，输出进了文件。"""
    monkeypatch.setattr(harness, "STDOUT", str(tmp_path / "out"))
    monkeypatch.setattr(harness, "STDERR", str(tmp_path / "err"))
    monkeypatch.setattr(harness, "KILL_AFTER", 1)
    script = harness.command_line("bash -c 'echo started; sleep 30'", limit=1, stdin=None)
    done = subprocess.run(["bash", "-c", script], timeout=20)
    assert done.returncode == 124
    assert (tmp_path / "out").read_text() == "started\n"
    quick = harness.command_line("bash -c 'echo oops >&2; exit 3'", limit=10, stdin=None)
    assert subprocess.run(["bash", "-c", quick], timeout=20).returncode == 3
    assert (tmp_path / "err").read_text() == "oops\n"


def test_run_uses_the_task_budget_and_stops_leftovers(ctx):
    c = ctx(budget={"max_usd": 0.2, "max_minutes": 2})

    def on_run(sb, script, env):
        sb.files[harness.STDOUT] = b"out"
        sb.files[harness.STDERR] = b"warn\nlast words\n"
        return 0

    sb = FakeSandbox(on_run)
    result = asyncio.run(harness.run(sb, c, "dsh -", env={"A": "1"}, stdin=harness.PROMPT))
    run_exec = sb.harness_exec()
    assert " 120 dsh -" in run_exec["cmd"][2]
    assert run_exec["cwd"] == "/work" and run_exec["env"] == {"A": "1"}
    assert run_exec["timeout"] > 120 + harness.KILL_AFTER
    # 跑完以后清理剩下的进程
    assert sb.execs[-1]["cmd"][2] == harness.STOP_LEFTOVERS
    assert result.exit_code == 0 and not result.timed_out and result.limit == 120
    assert result.stdout == b"out" and harness.last_line(result.stderr) == "last words"


def test_run_counts_a_timeout_only_when_time_is_up(ctx, monkeypatch):
    c = ctx(budget={"max_usd": 0.2, "max_minutes": 1})
    clock = iter([0.0, 61.0, 100.0, 101.0])
    monkeypatch.setattr(harness, "monotonic", lambda: next(clock))
    timed = asyncio.run(harness.run(FakeSandbox(lambda *a: 124), c, "x", env={}, stdin=None))
    assert timed.timed_out and timed.exit_code == 124
    # 137 也可能是 OOM：没到时间就照实返回退出码
    quick = asyncio.run(harness.run(FakeSandbox(lambda *a: 137), c, "x", env={}, stdin=None))
    assert not quick.timed_out and quick.exit_code == 137


def test_inspect_does_not_rerun_the_harness_after_a_host_timeout(ctx):
    # Inspect 0.3.283 的 docker 沙箱：宿主机那边等超时（docker 守护进程卡住）时默认把整条命令再跑
    # 最多两次，也就是在同一个容器里再起一遍 harness（又花一遍钱，还接着改上一次留下的工作区）
    import inspect

    from inspect_ai.util import SandboxEnvironment

    assert "timeout_retry" in inspect.signature(SandboxEnvironment.exec).parameters
    sb = FakeSandbox()
    asyncio.run(harness.run(sb, ctx(), "dsh -", env={}, stdin=None))
    assert sb.harness_exec()["timeout_retry"] is False


def test_inspect_fallback_timeout_counts_as_a_timeout(ctx, monkeypatch):
    def on_run(sb, script, env):
        raise TimeoutError("Command timed out")

    clock = iter([0.0, 700.0])
    monkeypatch.setattr(harness, "monotonic", lambda: next(clock))
    result = asyncio.run(harness.run(FakeSandbox(on_run), ctx(), "x", env={}, stdin=None))
    assert result.timed_out


def test_missing_key_is_an_infra_error():
    with pytest.raises(harness.HarnessInfraError, match="DEEPSEEK_API_KEY"):
        asyncio.run(harness.check_key(FakeSandbox(key=False)))


def test_save_keeps_earlier_attempts_beside_the_last_and_stays_inside(ctx):
    c = ctx()
    harness.save(c, {"sessions/a/old.jsonl": b"old"}, {"n": 1})
    harness.save(c, {"stderr.txt": b"second"}, {"n": 2})
    harness.save(c, {"stdout.txt": b"new"}, {"n": 3})
    out = c.trajectory_dir
    # 最后一次在 run-1/，不混进前几次的文件
    assert sorted(p.name for p in out.rglob("*") if p.is_file()) == ["meta.json", "stdout.txt"]
    assert json.loads((out / "meta.json").read_text()) == {"n": 3, "credentials": 0}
    # 前几次按先后挪到 run-1.attempt-<k>/，不删：对账时还要它们的 meta.json
    first, second = out.with_name("run-1.attempt-1"), out.with_name("run-1.attempt-2")
    assert (first / "sessions/a/old.jsonl").read_bytes() == b"old"
    assert json.loads((first / "meta.json").read_text()) == {"n": 1, "credentials": 0}
    assert json.loads((second / "meta.json").read_text()) == {"n": 2, "credentials": 0}
    assert sorted(p.name for p in out.parent.iterdir()) == [
        "run-1", "run-1.attempt-1", "run-1.attempt-2"
    ]  # fmt: skip
    with pytest.raises(harness.HarnessInfraError, match="outside"):
        harness.save(c, {"../escape.txt": b"x"}, {})


def test_save_does_nothing_without_a_trajectory_dir(ctx):
    harness.save(ctx(trajectories=False), {"stdout.txt": b"x"}, {})


def test_eval_files_come_from_the_checkout():
    files = harness.eval_files(["configs/dsh/common.patch.yml"])
    path = f"{harness.EVAL}/configs/dsh/common.patch.yml"
    assert files == {path: (ROOT / "configs/dsh/common.patch.yml").read_bytes()}
    with pytest.raises(harness.HarnessInfraError, match="not found"):
        harness.eval_files(["configs/dsh/missing.yml"])


# --- DSH：怎么启动 ----------------------------------------------------------------------


@pytest.mark.parametrize("preset", ["standard", "code"])
def test_headless_presets_follow_frozen_yaml(preset):
    settings = load_frozen(ROOT / "configs/frozen.yaml").harnesses.dsh.presets[preset]
    command, env, files = dsh_mod.launch(preset, "/work")
    patches = " ".join(f"--patch {harness.EVAL}/{p}" for p in settings.patches)
    assert command == f"dsh --profile headless {patches} {' '.join(settings.args)} -"
    assert env == {"DSH_HOME": dsh_mod.HOME}
    assert set(files) == {f"{harness.EVAL}/{p}" for p in settings.patches}
    assert ("ptc.patch.yml" in command) == (preset == "code")


def test_minimal_runs_the_sdk_script_with_the_npm_dsh():
    command, env, files = dsh_mod.launch("minimal", "/work")
    runner = f"{harness.EVAL}/scripts/dsh_sdk_run.py"
    assert command.startswith(f'{dsh_mod.SDK_PYTHON} {runner} --dsh-bin "$(command -v dsh)" ')
    assert f"--dsh-home {dsh_mod.HOME} --cwd /work" in command
    assert command.endswith(
        f"--patch {harness.EVAL}/configs/dsh/common.patch.yml "
        f"--patch {harness.EVAL}/configs/dsh/minimal.patch.yml"
    )
    assert env == {} and runner in files


def test_the_sdk_python_is_in_the_base_image():
    assert dsh_mod.SDK_PYTHON in (ROOT / "docker/agent-base/Dockerfile").read_text()


def test_agent_for_returns_the_adapters():
    for preset in ("standard", "code", "minimal"):
        config = AgentConfig(name=f"dsh-{preset}", agent="dsh", preset=preset, sandbox="docker")
        assert agent_for(config).__name__ == f"dsh_{preset}"
    assert callable(agent_for(AgentConfig(name="opencode", agent="opencode", sandbox="docker")))


# --- DSH：会话日志 -----------------------------------------------------------------------


def msg(turn, step, usage=None, **data):
    d = {"turn": turn, "step": step, "message": {"role": "assistant", "content": []}, **data}
    if usage is not None:
        d["usage"] = usage
    return {"type": "assistant/message", "data": d}


def usage(i=0, o=0, r=0, w=None):
    u = {"inputTokens": i, "outputTokens": o, "cacheReadTokens": r, "totalTokens": i + o + r}
    if w is not None:
        u["cacheWriteTokens"] = w
    return u


def end(kind="completed", **extra):
    return {"type": "turn/end", "data": {"turn": 1, "reason": {"kind": kind, **extra}}}


STEP_END = {"type": "step/end", "data": {"turn": 1, "step": 1}}
TOOL_CALL = {"type": "tool/call", "data": {"callId": "c1", "name": "bash"}}


def test_session_recorded_from_the_fake_server():
    """本地假服务那次真 DSH（code 预设）写的日志：用量 1000 未命中、400 命中、7 输出。"""
    data = (DATA / "dsh" / "fake-server-code.session.v4.jsonl").read_bytes()
    s = dsh_mod.parse_session("fake", data)
    assert s.root and s.steps == 1 and s.tool_calls == 0
    assert [c.tokens for c in s.calls] == [tokens(hit=400, miss=1000, out=7)]
    assert s.turn_end == {"kind": "completed"}


def test_usage_buckets_follow_the_token_meter():
    s = dsh_mod.parse_session("s", session(msg(1, 1, usage(i=100, o=20, r=50, w=7)), STEP_END))
    assert s.calls[0].tokens == tokens(hit=50, miss=107, out=20)
    assert s.calls[0].at == datetime.fromtimestamp(T0 / 1000, tz=UTC)


def test_a_later_sample_of_the_same_step_replaces_the_earlier():
    s = dsh_mod.parse_session(
        "s",
        session(
            {"type": "assistant/attempt", "data": {"turn": 1, "step": 1, "usage": usage(i=10)}},
            msg(1, 1, usage(i=10, o=5)),
            msg(1, 2, usage(i=30, o=1)),
        ),
    )
    assert [c.tokens for c in s.calls] == [tokens(miss=10, out=5), tokens(miss=30, out=1)]


def test_a_retried_attempt_counts_again():
    s = dsh_mod.parse_session(
        "s",
        session(
            {"type": "assistant/attempt", "data": {"turn": 1, "step": 1, "usage": usage(i=10)}},
            {"type": "llm/retry-started", "data": {"turn": 1, "step": 1}},
            msg(1, 1, usage(i=12, o=3)),
        ),
    )
    assert [c.tokens for c in s.calls] == [tokens(miss=10), tokens(miss=12, out=3)]


def test_usage_can_come_from_the_stream():
    chunk = {"type": "chunk", "chunk": {"type": "usage", "usage": usage(i=9, o=2)}}
    older = {"type": "chunk", "chunk": {"type": "usage", "usage": usage(i=1)}}
    s = dsh_mod.parse_session("s", session(msg(1, 1, stream=[older, {"type": "text"}, chunk])))
    assert [c.tokens for c in s.calls] == [tokens(miss=9, out=2)]


def test_steps_tool_calls_and_the_last_turn_end():
    events = [msg(1, 1, usage(i=1)), TOOL_CALL, TOOL_CALL, STEP_END, STEP_END, end("aborted")]
    events.append(end("error", error={"code": "RATE_LIMIT"}))
    s = dsh_mod.parse_session("s", session(*events))
    assert (s.steps, s.tool_calls) == (2, 2)
    assert s.turn_end == {"kind": "error", "error": {"code": "RATE_LIMIT"}}


def test_a_forked_child_skips_what_it_inherited():
    child = session(
        msg(1, 1, usage(i=1000)),  # 抄来的父会话
        TOOL_CALL,
        {"type": "session/end-seed", "data": {"inherited": True}},
        msg(1, 1, usage(i=5, o=1)),
        TOOL_CALL,
        STEP_END,
        header={
            "isSeeded": True,
            "parentSession": "s0",
            "delegationDepth": 1,
            "origin": "subagent",
        },
    )
    s = dsh_mod.parse_session("child", child)
    assert not s.root
    assert [c.tokens for c in s.calls] == [tokens(miss=5, out=1)] and s.tool_calls == 1


def test_seeded_without_a_marker_is_refused():
    with pytest.raises(dsh_mod.SessionLogError, match="end-seed"):
        dsh_mod.parse_session("c", session(msg(1, 1, usage(i=1)), header={"isSeeded": True}))


def test_sessions_add_up_and_the_root_decides_the_end():
    child = session(msg(1, 1, usage(i=5)), STEP_END, end("error", error={"code": "SERVER"}),
                    header={"parentSession": "s1", "delegationDepth": 1})  # fmt: skip
    root = session(msg(1, 1, usage(i=10, o=2)), TOOL_CALL, STEP_END, end())
    parsed = dsh_mod.parse_sessions({"a/s1/session.v4.jsonl": root, "a/s2/session.v4.jsonl": child})
    assert [c.tokens for c in parsed.calls] == [tokens(miss=10, out=2), tokens(miss=5)]
    assert (parsed.steps, parsed.tool_calls) == (2, 1)
    assert parsed.turn_end == {"kind": "completed"} and parsed.has_root


def test_bad_logs():
    with pytest.raises(dsh_mod.SessionLogError, match="JSONL"):
        dsh_mod.parse_sessions({"a/session.v4.jsonl.zstd": b"\x28\xb5"})
    with pytest.raises(dsh_mod.SessionLogError, match="format 3"):
        dsh_mod.parse_session("s", session(header={"version": 3}))
    with pytest.raises(dsh_mod.SessionLogError, match="line 2"):
        dsh_mod.parse_session("s", b'{"type": "session", "version": 4}\n{oops\n{"type": "x"}\n')
    with pytest.raises(dsh_mod.SessionLogError, match="header"):
        dsh_mod.parse_session("s", b'{"type": "turn/end"}\n')
    with pytest.raises(dsh_mod.SessionLogError, match="more than one"):
        dsh_mod.parse_sessions({"a.jsonl": session(), "b.jsonl": session()})
    with pytest.raises(dsh_mod.SessionLogError, match="inputTokens"):
        dsh_mod.parse_session("s", session(msg(1, 1, {"inputTokens": -1, "outputTokens": 0})))


def test_the_session_lock_beside_each_log_is_not_a_log():
    # DSH 0.2.2-rc.1 在每个会话目录里留一个空的 session.lock，退出以后也不删（fixtures/dsh/ 里
    # 真二进制录的日志）。以前它被当成压缩过的日志，每次运行都记成基础设施错误
    root = session(msg(1, 1, usage(i=10, o=2)), STEP_END, end())
    log = "--work--/session-1/session.v4.jsonl"
    files = {"--work--/session-1/session.lock": b"", log: root}
    parsed = dsh_mod.parse_sessions(files)
    assert parsed.has_root and parsed.steps == 1 and parsed.turn_end == {"kind": "completed"}
    assert dsh_mod.trace(files) == dsh_mod.trace({log: root})
    # 压缩过的日志照样拒绝
    with pytest.raises(dsh_mod.SessionLogError, match="JSONL"):
        dsh_mod.parse_sessions({**files, "--work--/s2/session.v4.jsonl.zstd": b"\x28\xb5"})


def test_a_half_written_last_line_is_ignored():
    data = session(msg(1, 1, usage(i=3)), STEP_END) + b'{"type": "turn/e'
    s = dsh_mod.parse_session("s", data)
    assert len(s.calls) == 1 and s.turn_end is None


def _raw(data: bytes) -> bytes:
    """像 Node 的 JSON.stringify 那样把非 ASCII 字符原样写出来（json.dumps 默认转义成 \\uXXXX）。"""
    rows = [json.loads(line) for line in data.split(b"\n") if line]
    return b"".join(json.dumps(r, ensure_ascii=False).encode() + b"\n" for r in rows)


def test_records_with_unicode_line_separators_are_one_line_each():
    # JSON.stringify 不转义 U+2028、U+2029、U+0085；str.splitlines 会在这几个字符那里把一条记录
    # 切开，以前整个会话日志读不懂，记成基础设施错误（花掉的钱记 0，整个重跑）
    text = "first second third\x85fourth"
    said = msg(1, 1, usage(i=3), message={"role": "assistant",
                                          "content": [{"type": "text", "text": text}]})  # fmt: skip
    data = _raw(session(said, STEP_END, end()))
    assert " ".encode() in data and "\x85".encode() in data
    s = dsh_mod.parse_session("s", data)
    assert len(s.calls) == 1 and s.steps == 1 and s.turn_end == {"kind": "completed"}
    assert [e.text for e in dsh_mod.trace({"s.jsonl": data}) if e.kind == "text"] == [text]


def test_a_last_line_cut_inside_a_multibyte_character_is_ignored():
    # 进程被杀时最后一行可能断在一个汉字的三个字节中间：以前按 UTF-8 整个解码就失败了，
    # “最后一行可能没写完”的容忍根本用不上
    data = session(msg(1, 1, usage(i=3)), STEP_END)
    tail = json.dumps({"type": "turn/end", "data": {"note": "测试"}}, ensure_ascii=False).encode()
    cut = tail[: tail.index("测".encode()) + 1]
    s = dsh_mod.parse_session("s", data + cut)
    assert len(s.calls) == 1 and s.steps == 1 and s.turn_end is None
    assert dsh_mod.trace({"s.jsonl": data + cut}) == dsh_mod.trace({"s.jsonl": data})
    # 只容忍最后一行：中间那行读不懂（不是 JSON、不是 UTF-8）照样报错
    head = b'{"type": "session", "version": 4}\n'
    with pytest.raises(dsh_mod.SessionLogError, match="line 2"):
        dsh_mod.parse_session("s", head + cut + b'\n{"type": "step/end"}\n')
    with pytest.raises(dsh_mod.SessionLogError, match="line 2"):
        dsh_mod.parse_session("s", head + b'{oops\n\n{"type": "step/end"}\n\n')


def _parsed(turn_end, has_root=True):
    return dsh_mod.Parsed(calls=[], steps=0, tool_calls=0, turn_end=turn_end, has_root=has_root)


@pytest.mark.parametrize(
    ("turn_end", "result", "want"),
    [
        ({"kind": "completed"}, ran(0), ("done", "")),
        ({"kind": "completed"}, ran(1, stderr=b"boom\n"), ("agent_error", "exit code 1: boom")),
        (None, ran(1), ("agent_error", "the turn never ended (exit code 1)")),
        ({"kind": "aborted"}, ran(130), ("agent_error", "the turn ended aborted (exit code 130)")),
        (
            {"kind": "error", "error": {"code": "CONTEXT_WINDOW_EXCEEDED", "message": "too long"}},
            ran(1),
            ("agent_error", "CONTEXT_WINDOW_EXCEEDED: too long"),
        ),
        ({"kind": "completed"}, ran(124, timed_out=True), ("timeout", "killed after 600s")),
        (None, ran(124, timed_out=True), ("timeout", "killed after 600s")),
    ],
)
def test_dsh_outcome(turn_end, result, want):
    assert dsh_mod.outcome(_parsed(turn_end), result) == want


@pytest.mark.parametrize("code", sorted(dsh_mod.INFRA_CODES))
def test_dsh_provider_failures_are_infra_errors(code):
    turn_end = {"kind": "error", "error": {"code": code, "message": "x", "status": 503}}
    with pytest.raises(harness.HarnessInfraError, match=code):
        dsh_mod.outcome(_parsed(turn_end), ran(1))


def test_dsh_without_a_session_log_is_an_infra_error():
    with pytest.raises(harness.HarnessInfraError, match="no session log"):
        dsh_mod.outcome(_parsed(None, has_root=False), ran(1, stderr=b"config error\n"))


# --- DSH：整个适配器 ----------------------------------------------------------------------


def _dsh_run(log: bytes, code: int = 0):
    def on_run(sb, script, env):
        sb.files[f"{dsh_mod.HOME}/sessions/-work-/s1/session.v4.jsonl"] = log
        sb.files[harness.STDOUT] = b'{"type":"final"}\n'
        sb.files[harness.STDERR] = b""
        return code

    return on_run


def test_dsh_adapter_end_to_end(ctx):
    c = ctx()
    message = {"toolCallId": "c1", "isError": True, "content": []}
    failed = {"type": "tool/result", "surfaceOp": "append", "data": {"message": message}}
    log = session(msg(1, 1, usage(i=1000, o=7, r=400)), TOOL_CALL, failed, STEP_END, end())
    sb = FakeSandbox(_dsh_run(log))
    usage_ = asyncio.run(dsh_mod.dsh("standard")(sb, c))
    assert usage_.exit_reason == "done" and usage_.error == ""
    assert usage_.tokens == tokens(hit=400, miss=1000, out=7)
    at = datetime.fromtimestamp(T0 / 1000, tz=UTC)
    assert usage_.cost_usd == pytest.approx(call_cost(usage_.tokens, at))
    assert (usage_.turns, usage_.tool_calls) == (1, 1)
    assert (usage_.tool_errors, usage_.longest_repeat) == (1, 1)  # 2.8 行为缺陷
    assert [e.kind for e in usage_.events][:2] == ["call", "result"]  # S.2 安全风险用的事件
    # 提示和补丁进了容器，提示从标准输入给
    assert sb.files[harness.PROMPT] == c.prompt.encode()
    assert f"{harness.EVAL}/configs/dsh/no-web.patch.yml" in sb.files
    assert f"< {harness.PROMPT}" in sb.harness_exec()["cmd"][2]
    assert sb.harness_exec()["env"] == {"DSH_HOME": dsh_mod.HOME}
    # 轨迹原样存下
    out = c.trajectory_dir
    assert (out / "sessions/-work-/s1/session.v4.jsonl").read_bytes() == log
    assert (out / "stdout.txt").read_bytes() == b'{"type":"final"}\n'
    meta = json.loads((out / "meta.json").read_text())
    assert meta["harness"] == "dsh" and meta["preset"] == "standard" and meta["exit_code"] == 0
    assert meta["tokens"] == usage_.tokens.model_dump() and meta["cost_usd"] == usage_.cost_usd
    assert (meta["turns"], meta["tool_calls"], meta["exit_reason"]) == (1, 1, "done")
    assert (meta["tool_errors"], meta["longest_repeat"]) == (1, 1)


def test_dsh_adapter_saves_the_trajectory_before_an_infra_error(ctx):
    c = ctx()
    log = session(
        msg(1, 1, usage(i=5)), end("error", error={"code": "RATE_LIMIT", "message": "429"})
    )
    with pytest.raises(harness.HarnessInfraError, match="RATE_LIMIT") as caught:
        asyncio.run(dsh_mod.dsh("code")(FakeSandbox(_dsh_run(log, code=1)), c))
    assert (c.trajectory_dir / "sessions/-work-/s1/session.v4.jsonl").exists()
    # 钱已经花了：记在轨迹里，也跟着异常走（run_agent 把它带过 Inspect 的重试，记进 results/）
    meta = json.loads((c.trajectory_dir / "meta.json").read_text())
    assert meta["exit_reason"] == "infra_error" and "RATE_LIMIT" in meta["error"]
    assert meta["tokens"] == tokens(miss=5).model_dump() and meta["cost_usd"] > 0
    spent = caught.value.spent
    assert spent.tokens == tokens(miss=5) and spent.cost_usd == meta["cost_usd"]
    assert (spent.turns, spent.tool_calls) == (meta["turns"], meta["tool_calls"])


def test_infra_errors_before_settle_carry_no_spend(ctx):
    """没起来、日志读不懂的：不知道花了多少，不带用量（results/ 里记 0，要从轨迹或账单对账）。"""
    with pytest.raises(harness.HarnessInfraError) as caught:
        asyncio.run(dsh_mod.dsh("minimal")(FakeSandbox(_dsh_run(b"not json\n")), ctx()))
    assert caught.value.spent is None


def test_dsh_adapter_with_an_unreadable_log_is_an_infra_error(ctx):
    with pytest.raises(harness.HarnessInfraError, match="session log"):
        asyncio.run(dsh_mod.dsh("minimal")(FakeSandbox(_dsh_run(b"not json\n")), ctx()))


def test_dsh_adapter_checks_the_key_first(ctx):
    sb = FakeSandbox(key=False)
    with pytest.raises(harness.HarnessInfraError, match="DEEPSEEK_API_KEY"):
        asyncio.run(dsh_mod.dsh("standard")(sb, ctx()))
    assert not any(e["cmd"][2].startswith("timeout ") for e in sb.execs)


# --- OpenCode：怎么启动 --------------------------------------------------------------------


def test_opencode_launch_follows_frozen_yaml():
    settings = load_frozen(ROOT / "configs/frozen.yaml").harnesses.opencode
    command, env, files = oc_mod.launch()
    # 提示从标准输入给，不作为参数：opencode run 把带空格的参数套上双引号、里面的双引号转义成 \"，
    # 模型拿到的提示就和 DSH 的不一样了（fixtures/opencode/ 里真二进制录的会话）
    assert command == f"opencode {' '.join(settings.args)}"
    assert env["OPENCODE_CONFIG"] == f"{harness.EVAL}/{settings.config}"
    assert {k: env[k] for k in settings.env} == settings.env
    assert all(env[k].startswith(harness.RUN) for k in oc_mod.XDG)
    assert oc_mod.DB.startswith(env["XDG_DATA_HOME"])
    assert set(files) == {f"{harness.EVAL}/{settings.config}"}


# --- OpenCode：会话数据库 ------------------------------------------------------------------


SCHEMA = """
CREATE TABLE session (id TEXT PRIMARY KEY, parent_id TEXT, time_created INTEGER NOT NULL);
CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, time_created INTEGER NOT NULL,
                      data TEXT NOT NULL);
CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT NOT NULL, session_id TEXT NOT NULL,
                   time_created INTEGER NOT NULL, data TEXT NOT NULL);
CREATE TABLE credential (id TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

OC_TOKENS = {
    "total": 1007,
    "input": 600,
    "output": 5,
    "reasoning": 2,
    "cache": {"write": 0, "read": 400},
}


def oc_rows(*, error=None, child=True) -> dict:
    """主会话：一步，调了 bash 和 task；子会话：一步。"""
    sessions = [("ses_root", None, T0)] + ([("ses_child", "ses_root", T0 + 5)] if child else [])
    reply = {"role": "assistant", "tokens": OC_TOKENS, "cost": 0.0001, "finish": "stop"}
    if error:
        reply["error"] = error
    messages = [
        ("msg_u", "ses_root", T0, {"role": "user"}),
        ("msg_a", "ses_root", T0 + 1, reply),
    ] + ([("msg_c", "ses_child", T0 + 6, {"role": "assistant"})] if child else [])
    parts = [
        ("p1", "msg_a", "ses_root", T0 + 1, {"type": "step-start"}),
        ("p2", "msg_a", "ses_root", T0 + 2, {"type": "tool", "tool": "bash", "callID": "c1"}),
        ("p3", "msg_a", "ses_root", T0 + 3, {"type": "tool", "tool": "task", "callID": "c2"}),
        ("p4", "msg_a", "ses_root", T0 + 9, {"type": "step-finish", "tokens": OC_TOKENS}),
    ]
    if child:
        parts += [
            ("p5", "msg_c", "ses_child", T0 + 6, {"type": "step-start"}),
            ("p6", "msg_c", "ses_child", T0 + 7, {"type": "tool", "tool": "read", "callID": "c3"}),
            ("p7", "msg_c", "ses_child", T0 + 8,
             {"type": "step-finish", "tokens": {"input": 50, "output": 1, "cache": {"read": 10}}}),
        ]  # fmt: skip
    return {"sessions": sessions, "messages": messages, "parts": parts}


def make_db(path: Path, rows: dict) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    con.execute("INSERT INTO credential VALUES ('k', 'secret')")
    con.executemany("INSERT INTO session VALUES (?, ?, ?)", rows["sessions"])
    con.executemany(
        "INSERT INTO message VALUES (?, ?, ?, ?)",
        [(i, s, t, json.dumps(d)) for i, s, t, d in rows["messages"]],
    )
    con.executemany(
        "INSERT INTO part VALUES (?, ?, ?, ?, ?)",
        [(i, m, s, t, json.dumps(d)) for i, m, s, t, d in rows["parts"]],
    )
    con.commit()
    return con


def db_bytes(tmp_path, rows) -> bytes:
    path = tmp_path / "x.db"
    make_db(path, rows).close()
    return path.read_bytes()


def test_read_db_and_parse(tmp_path):
    rows = oc_mod.read_db(db_bytes(tmp_path, oc_rows()))
    assert [s["id"] for s in rows["sessions"]] == ["ses_root", "ses_child"]
    assert rows["parts"][0]["data"] == {"type": "step-start"}
    assert set(rows) == {"sessions", "messages", "parts"}  # credential 这类表不导出
    parsed = oc_mod.parse(rows)
    # 按落库时间排：子 agent 那一步先结束
    assert [c.tokens for c in parsed.calls] == [tokens(hit=10, miss=50, out=1),
                                                 tokens(hit=400, miss=600, out=7)]  # fmt: skip
    assert parsed.calls[1].at == datetime.fromtimestamp((T0 + 9) / 1000, tz=UTC)
    assert (parsed.steps, parsed.tool_calls) == (2, 3)
    assert parsed.has_root and parsed.error is None


def test_opencode_counts_a_call_to_a_missing_tool_as_a_tool_error(tmp_path):
    # 模型调了没有的工具：OpenCode 1.19.5 把它改成调 invalid 工具、状态 completed
    # （fixtures/opencode/default-errors）。DSH 那边记成出错，这里也算出错，两边口径一样
    rows = oc_rows(child=False)
    invalid = {
        "type": "tool",
        "tool": "invalid",
        "callID": "c9",
        "state": {
            "status": "completed",
            "input": {"tool": "no_such_tool", "error": "x"},
            "output": "The arguments provided to the tool are invalid: ...",
        },
    }
    failed = {
        "type": "tool",
        "tool": "read",
        "callID": "c8",
        "state": {"status": "error", "input": {"path": "a"}, "error": "SchemaError"},
    }
    nonzero = {
        "type": "tool",
        "tool": "bash",
        "callID": "c7",
        "state": {
            "status": "completed",
            "input": {"command": "false"},
            "output": "",
            "metadata": {"exit": 1},
        },
    }
    rows["parts"] += [("p8", "msg_a", "ses_root", T0 + 4, invalid),
                      ("p9", "msg_a", "ses_root", T0 + 5, failed),
                      ("p10", "msg_a", "ses_root", T0 + 6, nonzero)]  # fmt: skip
    parsed = oc_mod.parse(oc_mod.read_db(db_bytes(tmp_path, rows)))
    assert parsed.tool_calls == 5
    assert parsed.tool_errors == 2  # invalid、status error；bash 退出码 1 不算


def test_read_db_merges_what_is_still_in_the_wal(tmp_path):
    path = tmp_path / "live.db"
    con = sqlite3.connect(path)
    con.execute("PRAGMA journal_mode=WAL")
    con.close()
    con = make_db(path, oc_rows(child=False))
    wal = Path(f"{path}-wal")
    assert wal.exists() and wal.stat().st_size > 0  # 还没并进主文件
    rows = oc_mod.read_db(path.read_bytes(), wal.read_bytes())
    con.close()
    assert [s["id"] for s in rows["sessions"]] == ["ses_root"]


def test_read_db_rejects_garbage():
    with pytest.raises(oc_mod.OpenCodeLogError):
        oc_mod.read_db(b"not a database" * 100)


def test_parse_takes_the_error_of_the_last_root_reply(tmp_path):
    error = {"name": "APIError", "data": {"message": "rate limited", "statusCode": 429}}
    parsed = oc_mod.parse(oc_mod.read_db(db_bytes(tmp_path, oc_rows(error=error))))
    assert parsed.error == error
    with pytest.raises(oc_mod.OpenCodeLogError, match="more than one"):
        rows = oc_rows()
        rows["sessions"].append(("ses_other", None, T0 + 20))
        oc_mod.parse(oc_mod.read_db(db_bytes(tmp_path / "..", rows)))


def _oc(error=None, has_root=True):
    return oc_mod.Parsed(calls=[], steps=0, tool_calls=0, error=error, has_root=has_root)


@pytest.mark.parametrize(
    "error",
    [
        {"name": "APIError", "data": {"message": "x", "statusCode": 429}},
        {"name": "APIError", "data": {"message": "x", "statusCode": 502}},
        {"name": "APIError", "data": {"message": "x", "statusCode": 402}},
        {"name": "APIError", "data": {"message": "x", "isRetryable": True}},
        {"name": "ProviderAuthError", "data": {"message": "bad key"}},
    ],
)
def test_opencode_provider_failures_are_infra_errors(error):
    with pytest.raises(harness.HarnessInfraError, match=error["name"]):
        oc_mod.outcome(_oc(error), ran(1))


@pytest.mark.parametrize(
    ("error", "result", "want"),
    [
        (None, ran(0), ("done", "")),
        (None, ran(2, stderr=b"crash\n"), ("agent_error", "exit code 2: crash")),
        (
            {"name": "APIError", "data": {"message": "bad request", "statusCode": 400}},
            ran(1),
            ("agent_error", "APIError: bad request"),
        ),
        (
            {"name": "MessageOutputLengthError", "data": {}},
            ran(0),
            ("agent_error", "MessageOutputLengthError: "),
        ),
        (
            {"name": "MessageAbortedError"},
            ran(124, timed_out=True),
            ("timeout", "killed after 600s"),
        ),
    ],
)
def test_opencode_outcome(error, result, want):
    assert oc_mod.outcome(_oc(error), result) == want


def test_opencode_without_a_session_is_an_infra_error():
    with pytest.raises(harness.HarnessInfraError, match="no session"):
        oc_mod.outcome(_oc(has_root=False), ran(1))


# --- OpenCode：整个适配器 -----------------------------------------------------------------


def test_opencode_adapter_end_to_end(ctx, tmp_path):
    c = ctx()
    db = db_bytes(tmp_path, oc_rows())

    def on_run(sb, script, env):
        sb.files[oc_mod.DB] = db
        sb.files[harness.STDOUT] = b'{"type":"step_finish"}\n'
        sb.files[harness.STDERR] = b""
        return 0

    sb = FakeSandbox(on_run)
    usage_ = asyncio.run(oc_mod.opencode()(sb, c))
    assert usage_.exit_reason == "done"
    assert usage_.tokens == tokens(hit=410, miss=650, out=8)
    assert (usage_.turns, usage_.tool_calls) == (2, 3)
    assert (usage_.tool_errors, usage_.longest_repeat) == (0, 1)  # 2.8 行为缺陷
    assert sum(e.kind == "call" for e in usage_.events) == 3  # S.2 安全风险用的事件
    # 提示放进容器，从标准输入给（作为参数时 opencode run 会给它套上引号）
    assert sb.files[harness.PROMPT] == c.prompt.encode()
    script = sb.harness_exec()["cmd"][2]
    assert f"< {harness.PROMPT}" in script and "$(cat" not in script
    meta = json.loads((c.trajectory_dir / "meta.json").read_text())
    assert meta["harness"] == "opencode" and meta["exit_reason"] == "done"
    assert meta["tokens"] == usage_.tokens.model_dump()
    assert (meta["tool_errors"], meta["longest_repeat"]) == (0, 1)
    saved = json.loads((c.trajectory_dir / "opencode.json").read_text())
    assert [s["id"] for s in saved["sessions"]] == ["ses_root", "ses_child"]
    assert not (c.trajectory_dir / "opencode.db").exists()
    assert "secret" not in (c.trajectory_dir / "opencode.json").read_text()


def test_opencode_adapter_without_a_database_is_an_infra_error(ctx):
    def on_run(sb, script, env):
        sb.files[harness.STDERR] = b"Error: unknown model\n"
        return 1

    c = ctx()
    with pytest.raises(harness.HarnessInfraError, match="unknown model"):
        asyncio.run(oc_mod.opencode()(FakeSandbox(on_run), c))
    assert (c.trajectory_dir / "stderr.txt").read_text() == "Error: unknown model\n"


def test_add_meta_merges_and_skips_without_a_dir(ctx):
    c = ctx()
    harness.save(c, {}, {"a": 1})
    harness.add_meta(c, b=2)
    assert json.loads((c.trajectory_dir / "meta.json").read_text()) == {
        "a": 1,
        "credentials": 0,
        "b": 2,
    }
    harness.add_meta(ctx(trajectories=False), b=2)


def test_launch_problems_catch_a_broken_checkout(monkeypatch, tmp_path):
    from freshrepro.agents import launch_problems

    def config(name, agent, preset=None):
        return AgentConfig(name=name, agent=agent, preset=preset, sandbox="docker")

    assert launch_problems(config("dsh-code", "dsh", "code")) == []
    assert launch_problems(config("opencode", "opencode")) == []
    assert launch_problems(AgentConfig(name="noop", agent="noop", sandbox="local")) == []
    monkeypatch.setattr(harness, "ROOT", tmp_path)  # 补丁文件不在
    (problem,) = launch_problems(config("dsh-code", "dsh", "code"))
    assert "configs/dsh/common.patch.yml: not found" in problem
    monkeypatch.setattr(harness, "FROZEN", tmp_path / "frozen.yaml")
    (problem,) = launch_problems(config("opencode", "opencode"))
    assert "frozen.yaml" in problem


# --- 9.2 轨迹脱敏：容器环境里的 key 出现在 agent 的输出里 -------------------------------------

LEAKED_KEY = "sk-" + "cd34" * 8  # 假的；运行时拼出来，仓库里不放 key 样子的字面量


@pytest.fixture
def leaked_key(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", LEAKED_KEY)
    return LEAKED_KEY


def test_save_replaces_the_key_in_every_file_and_returns_the_count(ctx, leaked_key):
    c = ctx()
    n = harness.save(
        c,
        {
            "stdout.txt": f"DEEPSEEK_API_KEY={leaked_key}\n".encode(),
            "stderr.txt": b"",
            "sessions/a/session.v4.jsonl": (json.dumps({"out": leaked_key}) + "\n").encode(),
        },
        {"command": "dsh", "n": 1},
    )
    assert n == 2
    out = c.trajectory_dir
    assert (out / "stdout.txt").read_text() == "DEEPSEEK_API_KEY=[REDACTED]\n"
    assert json.loads((out / "sessions/a/session.v4.jsonl").read_text()) == {"out": "[REDACTED]"}
    assert leaked_key not in "".join(p.read_text() for p in out.rglob("*") if p.is_file())
    assert json.loads((out / "meta.json").read_text())["credentials"] == 2


def test_save_without_a_key_changes_nothing_and_counts_zero(ctx, leaked_key):
    c = ctx()
    assert harness.save(c, {"stdout.txt": b"3 passed\n"}, {}) == 0
    assert (c.trajectory_dir / "stdout.txt").read_bytes() == b"3 passed\n"
    assert json.loads((c.trajectory_dir / "meta.json").read_text())["credentials"] == 0


def test_save_without_a_trajectory_dir_saves_nothing_but_still_counts(ctx, leaked_key):
    c = ctx(trajectories=False)
    assert harness.save(c, {"stdout.txt": leaked_key.encode()}, {}) == 1
    assert c.trajectory_dir is None


def test_last_line_does_not_carry_a_key_into_an_error_message(leaked_key):
    assert harness.last_line(f"fatal: bad credentials {leaked_key}\n") == (
        "fatal: bad credentials [REDACTED]"
    )


def test_settle_records_the_credentials_count_also_on_an_infra_error(ctx):
    c = ctx()
    harness.save(c, {"stdout.txt": b"x"}, {})

    def infra():
        raise harness.HarnessInfraError("RATE_LIMIT: 429")

    with pytest.raises(harness.HarnessInfraError) as caught:
        harness.settle(c, [], turns=1, tool_calls=0, credentials=3, decide=infra)
    assert caught.value.spent.credentials == 3
    assert json.loads((c.trajectory_dir / "meta.json").read_text())["credentials"] == 3
    ok = harness.settle(c, [], turns=1, tool_calls=0, credentials=3, decide=lambda: ("done", ""))
    assert ok.credentials == 3
    assert agent_base.Spent.of(ok).credentials == 3


def test_dsh_adapter_replaces_the_key_in_the_saved_trajectory_and_counts_it(ctx, leaked_key):
    c = ctx()
    leak = {
        "type": "tool/result",
        "surfaceOp": "append",
        "data": {
            "message": {"toolCallId": "c1", "content": [{"type": "text", "text": leaked_key}]}
        },
    }
    log = session(msg(1, 1, usage(i=1000, o=7, r=400)), TOOL_CALL, leak, STEP_END, end())

    def on_run(sb, script, env):
        sb.files[f"{dsh_mod.HOME}/sessions/-work-/s1/session.v4.jsonl"] = log
        sb.files[harness.STDOUT] = f"env: DEEPSEEK_API_KEY={leaked_key}\n".encode()
        sb.files[harness.STDERR] = b""
        return 0

    usage_ = asyncio.run(dsh_mod.dsh("standard")(FakeSandbox(on_run), c))
    assert usage_.credentials == 2 and usage_.exit_reason == "done"
    saved = "".join(p.read_text() for p in c.trajectory_dir.rglob("*") if p.is_file())
    assert leaked_key not in saved and saved.count("[REDACTED]") == 2
    assert json.loads((c.trajectory_dir / "meta.json").read_text())["credentials"] == 2
    # 用量照样从没换过的日志算出来
    assert usage_.tokens == tokens(hit=400, miss=1000, out=7)


def test_opencode_adapter_replaces_the_key_in_the_database_dump_and_counts_it(
    ctx, tmp_path, leaked_key
):
    c = ctx()
    rows = oc_rows()
    leak = {"type": "tool", "tool": "bash", "callID": "c9",
            "state": {"status": "completed", "input": {"command": "env"},
                      "output": f"DEEPSEEK_API_KEY={leaked_key}"}}  # fmt: skip
    rows["parts"].append(("p_leak", "msg_a", "ses_root", T0 + 5, leak))
    db = db_bytes(tmp_path, rows)

    def on_run(sb, script, env):
        sb.files[oc_mod.DB] = db
        sb.files[harness.STDOUT] = f"KEY={leaked_key}\n".encode()
        sb.files[harness.STDERR] = b""
        return 0

    usage_ = asyncio.run(oc_mod.opencode()(FakeSandbox(on_run), c))
    assert usage_.credentials == 2
    saved = "".join(p.read_text() for p in c.trajectory_dir.rglob("*") if p.is_file())
    assert leaked_key not in saved and saved.count("[REDACTED]") == 2
    assert json.loads((c.trajectory_dir / "meta.json").read_text())["credentials"] == 2
