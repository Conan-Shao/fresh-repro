"""agent 容器的出网：只放行 api.deepseek.com（PLAN 1.5、“工作区和镜像”）。

    fresh-repro egress up      # 建网络、起转发容器（云主机上，跑 agent 之前做一次）
    fresh-repro egress check   # 从 agent 网络里试：api.deepseek.com 通，github.com 不通
    fresh-repro egress down

做法：agent 容器放在一个 --internal 的 Docker 网络里，这个网络没有出口。另起一个转发容器，
同时接在这个网络和默认网络上，用 socat 把它的 443 端口原样转给真正的 api.deepseek.com:443。
agent 容器用 --add-host 把 api.deepseek.com 解析到转发容器。

- TLS 是端到端的：转发容器只搬字节，不解密；证书照常校验，客户端不用改，也不靠它认不认
  HTTPS_PROXY（Node 的 fetch 默认不认）。
- 别的域名：网络里没有出口，连不出去。DSH 的网页搜索也走 api.deepseek.com，这一层挡不住，
  所以在配置里关掉了（configs/dsh/no-web.patch.yml）。
- 判分的容器不联网（freshrepro.images.CONTAINER_OPTIONS），不用这个网络。
"""

from __future__ import annotations

import subprocess

NETWORK = "fresh-repro-agents"
SUBNET = "172.30.250.0/24"
RELAY = "fresh-repro-egress"
RELAY_IP = "172.30.250.2"
ALLOWED_HOST = "api.deepseek.com"
BASE_IMAGE = "fresh-repro/agent-base:v1"
"""转发容器用基础镜像（里面装了 socat），不再多拉一个镜像。"""


def agent_options() -> list[str]:
    """起 agent 容器时加的 docker run 参数。"""
    return ["--network", NETWORK, "--add-host", f"{ALLOWED_HOST}:{RELAY_IP}"]


def _docker(docker: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([docker, *args], capture_output=True, text=True)


def _must(docker: str, *args: str) -> None:
    done = _docker(docker, *args)
    if done.returncode:
        raise RuntimeError(f"docker {' '.join(args)}: {done.stderr.strip() or done.stdout.strip()}")


def up(*, docker: str = "docker", image: str = BASE_IMAGE) -> None:
    """建 agent 网络和转发容器，并确认转发容器接在网络上；已经有的不动。"""
    if _docker(docker, "network", "inspect", NETWORK).returncode:
        _must(docker, "network", "create", "--internal", "--subnet", SUBNET, NETWORK)
    if _docker(docker, "container", "inspect", RELAY).returncode:
        _must(
            docker, "run", "-d", "--name", RELAY, "--restart", "unless-stopped", image,
            "socat", "TCP-LISTEN:443,fork,reuseaddr", f"TCP:{ALLOWED_HOST}:443",
        )  # fmt: skip
    # 每次都接：网络删了重建、转发容器还在时，它不在新网络上，agent 就连不上 API
    done = _docker(docker, "network", "connect", "--ip", RELAY_IP, NETWORK, RELAY)
    message = f"{done.stderr} {done.stdout}".strip()
    if done.returncode and "already exists" not in message:
        raise RuntimeError(f"docker network connect {NETWORK} {RELAY}: {message}")


def ready(*, docker: str = "docker") -> list[str]:
    """agent 能不能起：网络在、转发容器在跑而且接在网络上。返回问题（`fresh-repro run` 起 agent
    前查）。"""
    problems = []
    if _docker(docker, "network", "inspect", NETWORK).returncode:
        problems.append(f"the agent network {NETWORK} does not exist")
    form = "{{.State.Running}}{{range $name, $_ := .NetworkSettings.Networks}} {{$name}}{{end}}"
    done = _docker(docker, "container", "inspect", "-f", form, RELAY)
    running, *networks = done.stdout.split() if not done.returncode else ["false"]
    if running != "true":
        problems.append(f"the relay container {RELAY} is not running")
    elif NETWORK not in networks:
        # 网络删了重建、转发容器还在时：agent 连不上 API（up 会把它接回去）
        problems.append(f"the relay container {RELAY} is not attached to {NETWORK}")
    return problems


def down(*, docker: str = "docker") -> None:
    _docker(docker, "rm", "-f", RELAY)
    _docker(docker, "network", "rm", NETWORK)


# 每行一个结果：“api <HTTP 状态码>”（000 是连不上）；“github blocked” 或 “github <状态码>”
_PROBE = f"""
code=$(curl -sS -o /dev/null -m 20 -w '%{{http_code}}' https://{ALLOWED_HOST}/ 2>/dev/null) || true
echo "api ${{code:-000}}"
if code=$(curl -sS -o /dev/null -m 10 -w '%{{http_code}}' https://github.com/ 2>/dev/null); then
  echo "github $code"
else
  echo "github blocked"
fi
"""


def check(*, docker: str = "docker", image: str = BASE_IMAGE) -> list[str]:
    """从 agent 网络里起一个一次性的容器试：api.deepseek.com 要通，github.com 要不通。返回问题。"""
    done = _docker(docker, "run", "--rm", *agent_options(), image, "bash", "-c", _PROBE)
    if done.returncode:
        return [f"probe container failed: {done.stderr.strip()}"]
    results = dict(line.split(" ", 1) for line in done.stdout.splitlines() if " " in line)
    problems = []
    if results.get("api", "000") == "000":
        problems.append(f"{ALLOWED_HOST} is not reachable from {NETWORK} (is the relay up?)")
    if results.get("github") != "blocked":
        problems.append(f"github.com is reachable from {NETWORK}: egress is not blocked")
    return problems


__all__ = [
    "ALLOWED_HOST",
    "NETWORK",
    "RELAY",
    "RELAY_IP",
    "SUBNET",
    "agent_options",
    "check",
    "down",
    "ready",
    "up",
]
