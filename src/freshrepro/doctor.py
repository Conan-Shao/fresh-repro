"""云主机的环境自检：`fresh-repro doctor`（docs/cloud-runbook.md 第 0、1 阶段）。

一条命令把跑评测要的东西查一遍，缺什么列出来。每一项四种结果：

- ok：好了
- todo：后面的阶段才做（比如第 1 阶段建基础镜像、第 3 阶段建题目镜像、第 10 阶段才要评委的 key、
  项目和凭据），不算问题
- warn：能跑，但低于推荐的配置（16 核 / 32 GB / 120 GB 空闲盘），或者版本和 CI 不一样
- fail：第 0 阶段就该好的没好（Docker 不通、DeepSeek 的 key 没设、低于最低配置、
  frozen.yaml 和实际配置对不上）。有 fail 时退出码是 1

评委按 configs/judge.yaml 查（freshrepro.judge_spec.needs）：Inspect 这个服务商要的包没装是 fail
（pyproject.toml 和评委对不上），环境变量、Google 的默认凭据（Vertex）没有是 todo。换了评委
doctor 跟着换。

key 只看设没设，不打印、不检查值。只读不写：不建镜像、不起网络，也不调评委（judge ping 才调）。
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from freshrepro import egress, images

Status = Literal["ok", "todo", "warn", "fail"]
GB = 1024**3

MIN_CPUS, GOOD_CPUS = 8, 16
MIN_MEMORY, GOOD_MEMORY = 16 * GB, 32 * GB
MIN_DISK, GOOD_DISK = 50 * GB, 120 * GB
"""最低和推荐（runbook 第 0 阶段；空闲盘按 SWT-bench 建议的 120 GB）。"""
MEMORY_SLACK = 0.9
"""系统报的总内存比标称的少一点（内核、显存保留），32 GB 的机器常报 31.x GiB。"""


@dataclass(frozen=True)
class Check:
    name: str
    status: Status
    detail: str


def _memory() -> int:
    """/proc/meminfo 的 MemTotal，字节；读不到时是 0。"""
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def _disk_free(path: str) -> int:
    return shutil.disk_usage(path).free


def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):  # 父包都没装（找 google.genai 时 google 不在）
        return False


def _on_gce() -> bool:
    """是不是 Google Compute Engine 的虚拟机：看 DMI 的产品名，不联网。"""
    try:
        return "Google" in Path("/sys/class/dmi/id/product_name").read_text()
    except OSError:
        return False


def _google_credentials(env: Mapping[str, str], on_gce: Callable[[], bool]) -> Check:
    """Vertex 用的 Google 默认凭据（ADC）找不找得到；不联网、不读凭据的内容。"""
    name = "Google credentials"
    if env.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip():
        return Check(name, "ok", "GOOGLE_APPLICATION_CREDENTIALS is set")
    if env.get("CLOUDSDK_CONFIG"):
        gcloud = Path(env["CLOUDSDK_CONFIG"])
    else:
        gcloud = Path(env.get("HOME") or Path.home()) / ".config" / "gcloud"
    if (gcloud / "application_default_credentials.json").is_file():
        return Check(name, "ok", "from gcloud auth application-default login")
    if on_gce():
        return Check(name, "ok", "the VM's service account (it needs the Vertex AI User role)")
    return Check(name, "todo", "none found; on the cloud host the VM's service account is used "
                 "(stage 10)")  # fmt: skip


def _judge_checks(
    judge_file: Path,
    root: Path,
    env: Mapping[str, str],
    has_module: Callable[[str], bool],
    on_gce: Callable[[], bool],
) -> list[Check]:
    """评委（configs/judge.yaml）要的包、环境变量、凭据。"""
    from freshrepro import judge_spec
    from freshrepro.judge import generate_config

    try:
        spec = judge_spec.load(judge_file)
        generate_config(spec)  # generate 里写错的键 Inspect 的 GenerateConfig 才查得出来
    except judge_spec.JudgeSpecError as exc:
        return [Check("judge", "fail", str(exc).splitlines()[0])]
    try:
        shown = judge_file.resolve().relative_to(root.resolve())
    except ValueError:
        shown = judge_file
    out = [Check("judge", "ok", f"{spec.model} ({shown})")]
    need = judge_spec.needs(spec, dict(env))
    if need is None:
        out.append(Check("judge credentials", "warn", f"doctor does not know what the "
                         f"{spec.provider} provider needs: see Inspect's docs"))  # fmt: skip
        return out
    if has_module(need.module):
        out.append(Check("judge package", "ok", need.package))
    else:
        out.append(Check("judge package", "fail", f"{need.package} is not installed; the judge "
                         "needs it: add it to pyproject.toml"))  # fmt: skip
    for group in need.env:
        name = " or ".join(group)
        if any(env.get(var, "").strip() for var in group):
            out.append(Check(name, "ok", "set"))
        else:
            out.append(Check(name, "todo", "not set; the judge needs it in stage 10"))
    if need.adc:
        out.append(_google_credentials(env, on_gce))
    return out


def _frozen_problems(root: Path) -> tuple[list[str], list[str]]:
    """(错误, 提醒)：fresh-repro frozen check 的结果。"""
    from freshrepro.frozen import check, load_frozen

    return check(load_frozen(root / "configs" / "frozen.yaml"), root)


def _size(
    name: str, have: float, low: float, good: float, *, unit: str, slack: float = 1.0
) -> Check:
    """和最低、推荐的配置比。unit 是 "GB" 时按字节显示成 GB；slack 只用在比较上。"""

    def shown(x: float) -> str:
        return f"{x / GB:.0f} GB" if unit == "GB" else f"{x:.0f} {unit}"

    seen = have / slack
    if seen < low:
        return Check(name, "fail", f"{shown(have)}, below the minimum {shown(low)}")
    if seen < good:
        return Check(name, "warn", f"{shown(have)}, below the recommended {shown(good)}")
    return Check(name, "ok", shown(have))


def run_checks(
    *,
    docker: str = "docker",
    root: Path = Path("."),
    env: Mapping[str, str] = os.environ,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
    disk_free: Callable[[str], int] = _disk_free,
    cpus: Callable[[], int | None] = os.cpu_count,
    memory: Callable[[], int] = _memory,
    judge_file: Path | None = None,
    has_module: Callable[[str], bool] = _has_module,
    on_gce: Callable[[], bool] = _on_gce,
) -> list[Check]:
    """全部检查，按 runbook 的顺序。参数都是为了测试能换成假的。"""
    from freshrepro.frozen import FrozenError, load_frozen
    from freshrepro.task import TaskFormatError, load_tasks

    root = Path(root)
    out: list[Check] = []
    version = ".".join(map(str, sys.version_info[:3]))
    out.append(Check("Python", "ok" if sys.version_info >= (3, 12) else "fail", version))

    try:
        ci_uv = load_frozen(root / "configs" / "frozen.yaml").images.uv
    except FrozenError:
        ci_uv = None  # 下面 frozen.yaml 那一项会报
    uv = run(["uv", "--version"], capture_output=True, text=True) if which("uv") else None
    if uv is None or uv.returncode:
        out.append(Check("uv", "fail", "not installed (docs/cloud-runbook.md stage 0)"))
    else:
        have = uv.stdout.split()[1] if len(uv.stdout.split()) > 1 else uv.stdout.strip()
        if ci_uv is None or have == ci_uv:
            out.append(Check("uv", "ok", have))
        else:
            out.append(Check("uv", "warn", f"{have}; CI and the images use {ci_uv}"))
    out.append(Check("git", "ok", "installed") if which("git") else
               Check("git", "fail", "not installed"))  # fmt: skip

    docker_ok = False
    docker_root = None
    if which(docker) is None:
        out.append(Check("Docker", "fail", "not installed (stage 0: Docker Engine from apt)"))
    else:
        done = run([docker, "version", "--format", "{{.Server.Version}}"],
                   capture_output=True, text=True)  # fmt: skip
        if done.returncode:
            out.append(Check("Docker", "fail", "the daemon is not reachable: is your user in the "
                             "docker group (log out and back in)?"))  # fmt: skip
        else:
            docker_ok = True
            out.append(Check("Docker", "ok", done.stdout.strip()))
            info = run([docker, "info", "--format", "{{.DockerRootDir}}"],
                       capture_output=True, text=True)  # fmt: skip
            docker_root = info.stdout.strip() if not info.returncode else None

    out.append(_size("CPU", cpus() or 0, MIN_CPUS, GOOD_CPUS, unit="cores"))
    out.append(_size("memory", memory(), MIN_MEMORY, GOOD_MEMORY, unit="GB", slack=MEMORY_SLACK))
    frees = []
    for path in [str(root.resolve()), *([docker_root] if docker_root else [])]:
        try:
            frees.append((disk_free(path), path))
        except OSError:
            continue  # Docker 的目录普通用户可能读不了
    if frees:
        free, where = min(frees)
        disk = _size("disk", free, MIN_DISK, GOOD_DISK, unit="GB")
        detail = disk.detail.replace(" GB", f" GB free in {where}", 1)
        out.append(Check("disk", disk.status, detail))

    deepseek = env.get("DEEPSEEK_API_KEY", "").strip()
    out.append(Check("DEEPSEEK_API_KEY", "ok", "set") if deepseek else Check(
        "DEEPSEEK_API_KEY", "fail", "not set: export it in your own shell (stage 0)"))  # fmt: skip
    judge_file = judge_file or root / "configs" / "judge.yaml"
    out += _judge_checks(judge_file, root, env, has_module, on_gce)

    try:
        errors, warnings = _frozen_problems(root)
    except (FrozenError, TaskFormatError, OSError, ValueError) as exc:  # 读不了也是 fail
        errors, warnings = [str(exc).splitlines()[0]], []
    if errors:
        out.append(Check("frozen.yaml", "fail", f"{len(errors)} errors, first: {errors[0]}"))
    elif warnings:
        out.append(Check("frozen.yaml", "warn", f"{len(warnings)} changes, first: {warnings[0]}"))
    else:
        out.append(Check("frozen.yaml", "ok", "matches the configs"))

    if docker_ok:
        if images.missing_images([egress.BASE_IMAGE], docker=docker):
            out.append(
                Check("agent base image", "todo", f"{egress.BASE_IMAGE} not built (stage 1)")
            )
        else:
            out.append(Check("agent base image", "ok", egress.BASE_IMAGE))
        problems = egress.ready(docker=docker)
        if problems:
            hint = f"not up: uv run fresh-repro egress up (stage 1); {problems[0]}"
            out.append(Check("egress network", "todo", hint))
        else:
            out.append(Check("egress network", "ok", "up"))
        try:
            wanted = sorted({td.task.image for td in load_tasks(root / "tasks")})
        except TaskFormatError as exc:
            out.append(Check("task images", "fail", str(exc).splitlines()[0]))
            return out
        missing = images.missing_images(wanted, docker=docker)
        built = len(wanted) - len(missing)
        if missing:
            hint = f"{built} of {len(wanted)} built (stage 3: docs/4.1-images.md)"
            out.append(Check("task images", "todo", hint))
        else:
            out.append(Check("task images", "ok", f"{built} built"))
    return out


_LABELS = {"ok": "ok", "todo": "todo", "warn": "WARN", "fail": "FAIL"}


def render(checks: list[Check]) -> str:
    lines = [f"{_LABELS[c.status]:<5} {c.name:<18} {c.detail}" for c in checks]
    counts = {s: sum(c.status == s for c in checks) for s in _LABELS}
    lines.append("")
    lines.append(", ".join(f"{n} {s}" for s, n in counts.items()))
    return "\n".join(lines) + "\n"


def exit_code(checks: list[Check]) -> int:
    return 1 if any(c.status == "fail" for c in checks) else 0


__all__ = ["Check", "exit_code", "render", "run_checks"]
