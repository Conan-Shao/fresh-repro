"""noop：什么都不改。应该判挂（没有新增或改动的测试）。"""

from __future__ import annotations

from inspect_ai.util import SandboxEnvironment

from freshrepro.agents.base import Context, Usage


async def noop(sb: SandboxEnvironment, ctx: Context) -> Usage:
    return Usage.zero()
