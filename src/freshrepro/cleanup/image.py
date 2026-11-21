"""磁盘清理的场景镜像：从 docker/cleanup.Dockerfile.in 生成 cleanup/Dockerfile（D.2）。

    fresh-repro images dockerfiles            # 连同题目镜像一起写
    fresh-repro images dockerfiles --check    # 只检查是不是最新的

所有场景共用一个镜像（scenario.IMAGE）：FROM 1.5 的 agent 基础镜像，只多一个空的 /home/user。
目录树每个样本现建，改了场景不用重建镜像。构建只在云主机上做（docs/cloud-runbook.md“第三步”）。
"""

from __future__ import annotations

from pathlib import Path

from freshrepro.cleanup.scenario import IMAGE, ROOT
from freshrepro.images import ImagesError

TEMPLATE = "cleanup.Dockerfile.in"
DOCKERFILE = "Dockerfile"


def render(template: str) -> str:
    text = template.replace("@@IMAGE@@", IMAGE).replace("@@ROOT@@", ROOT)
    if "@@" in text:
        raise ImagesError(f"{TEMPLATE}: unknown placeholders left")
    return text


def write_dockerfile(
    cleanup_dir: str | Path, docker_dir: str | Path, *, check: bool = False
) -> str:
    """写 cleanup_dir/Dockerfile。返回 written、unchanged 或 stale（check 时过期了）。"""
    text = render((Path(docker_dir) / TEMPLATE).read_text(encoding="utf-8"))
    target = Path(cleanup_dir) / DOCKERFILE
    if target.is_file() and target.read_text(encoding="utf-8") == text:
        return "unchanged"
    if check:
        return "stale"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return "written"


__all__ = ["DOCKERFILE", "TEMPLATE", "render", "write_dockerfile"]
