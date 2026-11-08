"""用 DSH 的 Python SDK 跑一次 minimal 预设（sdk-minimal profile），给 1.2 录轨迹、以后的适配器用。

headless 选不了 minimal：它只是 Web 端的预设，SDK 的 sdk-minimal profile 是同一套组合
（docs/1.2-dsh.md）。在 agent 容器里、用装了 deepseek-harness-sdk 的 Python 跑，
不依赖 freshrepro。提示从标准输入读：

    python dsh_sdk_run.py --dsh-bin "$(command -v dsh)" --dsh-home /dsh/minimal --cwd /work \\
        --patch /opt/eval/dsh/common.patch.yml --patch /opt/eval/dsh/minimal.patch.yml < prompt.txt

--dsh-bin 指向 npm 装的 dsh，三个预设用同一个 DSH 版本（PyPI 上 SDK 自带的运行时落后于 npm）。
DEEPSEEK_API_KEY 从环境变量读。标准输出一行 JSON：session_id、finish_reason、final_response；
finish_reason 是 completed 时退出码 0，否则 1（和 headless 一样）。SDK 自己出错（启动超时、
连接断了）时没有这一行，错误在标准错误里，退出码 1。会话日志在 --dsh-home 的 sessions/ 下。
"""

import argparse
import json
import sys

# 1.4 定的模型（PLAN“已定的技术决定”）。推理强度和最大输出写在 minimal.patch.yml 里。
PROVIDER = "deepseek-official"
MODEL = "deepseek-flash"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dsh-bin", required=True, help="dsh 可执行文件")
    parser.add_argument("--dsh-home", required=True, help="这次运行专用的 DSH_HOME")
    parser.add_argument("--cwd", default=".", help="agent 的工作区")
    parser.add_argument("--patch", action="append", default=[], help="配置补丁，按顺序叠加")
    args = parser.parse_args(argv)
    prompt = sys.stdin.read()
    if not prompt.strip():
        parser.error("empty prompt on stdin")

    from deepseek_harness import DeepSeekHarness

    with DeepSeekHarness(
        provider=PROVIDER,
        model=MODEL,
        profile="sdk-minimal",
        patches=tuple(args.patch),
        dsh_bin=args.dsh_bin,
        dsh_home=args.dsh_home,
        cwd=args.cwd,
    ) as harness:
        result = harness.run(prompt)
    print(
        json.dumps(
            {
                "session_id": result.session_id,
                "finish_reason": result.finish_reason,
                "final_response": result.final_response,
            },
            ensure_ascii=False,
        )
    )
    return 0 if result.finish_reason == "completed" else 1


if __name__ == "__main__":
    sys.exit(main())
