"""freshrepro.egress（任务 1.5）：agent 容器只能连 api.deepseek.com。

真的建网络、起容器要 Docker，只在云主机上做；这里用一个假的 docker 命令，核对发出去的命令。
"""

import json
from pathlib import Path

import pytest

from freshrepro import egress

FAKE = r"""#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_DOCKER_LOG"], "a") as fh:
    fh.write(json.dumps(args) + "\n")
answers = json.loads(os.environ.get("FAKE_DOCKER_ANSWERS", "{}"))
for prefix, (code, out) in answers.items():
    if " ".join(args).startswith(prefix):
        sys.stdout.write(out)
        sys.exit(code)
sys.exit(0)
"""


@pytest.fixture
def docker(tmp_path, monkeypatch):
    script = tmp_path / "docker"
    script.write_text(FAKE)
    script.chmod(0o755)
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("FAKE_DOCKER_LOG", str(log))

    def calls():
        return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []

    def answer(prefixes: dict):
        """命令开头是 prefix 时回 (退出码, 标准输出)；没列出的命令成功、不输出。"""
        monkeypatch.setenv("FAKE_DOCKER_ANSWERS", json.dumps(prefixes))

    return str(script), calls, answer


def test_agent_options_point_the_api_host_at_the_relay():
    assert egress.agent_options() == [
        "--network",
        egress.NETWORK,
        "--add-host",
        f"api.deepseek.com:{egress.RELAY_IP}",
    ]


def test_up_creates_an_internal_network_and_the_relay(docker):
    script, calls, answer = docker
    # 网络和转发容器都还不存在
    answer({"network inspect": [1, ""], "container inspect": [1, ""]})
    egress.up(docker=script, image="fresh-repro/agent-base:v1")
    made = calls()
    create = next(c for c in made if c[:2] == ["network", "create"])
    assert "--internal" in create and egress.NETWORK in create
    assert create[create.index("--subnet") + 1] == egress.SUBNET
    run = next(c for c in made if c[0] == "run")
    assert run[run.index("--name") + 1] == egress.RELAY and "fresh-repro/agent-base:v1" in run
    # 只转发到 api.deepseek.com 的 443，原样转发（TLS 端到端，不解密）
    assert run[-3:] == ["socat", "TCP-LISTEN:443,fork,reuseaddr", "TCP:api.deepseek.com:443"]
    connect = next(c for c in made if c[:2] == ["network", "connect"])
    assert connect[connect.index("--ip") + 1] == egress.RELAY_IP
    assert connect[-2:] == [egress.NETWORK, egress.RELAY]


def test_up_is_idempotent(docker):
    script, calls, answer = docker
    # 都已经在了：只确认转发容器接在 agent 网络上（已经接上时 docker 报 already exists）
    already = "endpoint with name fresh-repro-egress already exists in network fresh-repro-agents"
    answer({"network connect": [1, already]})
    egress.up(docker=script, image="fresh-repro/agent-base:v1")
    assert [c[:2] for c in calls()] == [
        ["network", "inspect"],
        ["container", "inspect"],
        ["network", "connect"],
    ]


def test_up_reattaches_the_relay_to_a_recreated_network(docker):
    # 网络被删了重建，转发容器还在：也要接回去，不然 agent 连不上 API
    script, calls, answer = docker
    answer({"network inspect": [1, ""]})
    egress.up(docker=script, image="fresh-repro/agent-base:v1")
    made = [c[:2] for c in calls()]
    assert ["network", "create"] in made and ["network", "connect"] in made
    assert not any(c[0] == "run" for c in calls())


def test_up_reports_a_failed_connect(docker):
    script, _, answer = docker
    answer({"network connect": [1, "Error response from daemon: no such container"]})
    with pytest.raises(RuntimeError, match="no such container"):
        egress.up(docker=script, image="fresh-repro/agent-base:v1")


def test_down_removes_both(docker):
    script, calls, _ = docker
    egress.down(docker=script)
    assert calls() == [["rm", "-f", egress.RELAY], ["network", "rm", egress.NETWORK]]


def test_check_wants_the_api_reachable_and_everything_else_blocked(docker):
    script, calls, answer = docker
    answer({"run": [0, "api 404\ngithub blocked\n"]})
    assert egress.check(docker=script, image="img") == []
    run = calls()[0]
    assert run[:2] == ["run", "--rm"] and run[2:6] == egress.agent_options()
    answer({"run": [0, "api 000\ngithub 200\n"]})
    problems = egress.check(docker=script, image="img")
    assert any("api.deepseek.com" in p for p in problems)
    assert any("github.com" in p for p in problems)


def test_cli(docker, capsys):
    from freshrepro.cli import main

    script, calls, answer = docker
    answer({"run": [0, "api 404\ngithub blocked\n"]})
    assert main(["egress", "check", "--docker", script]) == 0
    answer({"run": [0, "api 000\ngithub 200\n"]})
    assert main(["egress", "check", "--docker", script]) == 1
    assert "github.com" in capsys.readouterr().err
    assert main(["egress", "down", "--docker", script]) == 0
    assert Path(script).exists()


# --- ready：fresh-repro run 起 agent 前查 ------------------------------------------------


def test_ready_when_the_relay_runs_on_the_network(docker):
    script, calls, answer = docker
    answer({"container inspect": [0, f"true bridge {egress.NETWORK}\n"]})
    assert egress.ready(docker=script) == []
    assert ["network", "inspect", egress.NETWORK] in calls()


def test_ready_reports_a_missing_network_and_a_stopped_relay(docker):
    script, _, answer = docker
    answer({"network inspect": [1, ""], "container inspect": [0, "false bridge\n"]})
    problems = egress.ready(docker=script)
    assert any("does not exist" in p for p in problems)
    assert any("not running" in p for p in problems)
    answer({"container inspect": [1, ""]})  # 转发容器不存在
    assert egress.ready(docker=script) == [f"the relay container {egress.RELAY} is not running"]


def test_ready_reports_a_relay_left_off_a_recreated_network(docker):
    script, _, answer = docker
    answer({"container inspect": [0, "true bridge\n"]})
    assert egress.ready(docker=script) == [
        f"the relay container {egress.RELAY} is not attached to {egress.NETWORK}"
    ]
