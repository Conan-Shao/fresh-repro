"""文档里写的 fresh-repro 命令都要对得上 CLI：子命令、参数、--config 指的文件。

云主机上是照着 docs/cloud-runbook.md 等文档一条条敲的，参数名写错要到那时才发现。这里把仓库里
所有 .md 的命令拿出来核对：

- 代码块里的命令：整条交给 argparse 解析（少了必填参数、取值不在可选范围里都会报错）
- 正文里 `反引号` 里的命令：常常只是提到一个命令（`fresh-repro run`），只查子命令和参数名
- 循环变量取第一个值（for c in dsh-standard ...），同一文档里 N=5 这样的赋值照用（值是 $(...) 的，
  比如算题号列表的，当成一道玩具题）；别处定义的 $变量和 <run_id> 一样当占位符，不核对
"""

from __future__ import annotations

import argparse
import contextlib
import io
import re
import shlex
from pathlib import Path

import pytest

from freshrepro.cli import build_parser

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", ".venv", ".claude", "node_modules", "dist"}


def _docs() -> list[Path]:
    return sorted(p for p in ROOT.rglob("*.md") if not SKIP_DIRS & set(p.relative_to(ROOT).parts))


def _snippets(text: str) -> list[tuple[int, str, bool]]:
    """(行号, 命令所在的文字, 是不是代码块里的)。"""
    out, in_block = [], False
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("```"):
            in_block = not in_block
            continue
        if in_block:
            out.append((number, re.sub(r"(^|\s)#.*", "", line), True))  # 去掉 shell 注释
        else:
            out += [(number, span, False) for span in re.findall(r"`([^`]+)`", line)]
    return [s for s in out if re.search(r"\bfresh-repro\s", s[1])]


def _assignments(text: str) -> dict[str, str]:
    """VAR=值；值是 $(...) 的（比如算出题号列表的）当成一道玩具题。"""
    return {
        var: "toy-pager" if value.startswith("$(") else value
        for var, value in re.findall(r"(?:^|[\s;])(\w+)=(\$\(|[^\s;]+)", text, re.M)
    }


def _expand(line: str, defined: dict[str, str]) -> str:
    values = defined | _assignments(line)
    values |= {var: first for var, first in re.findall(r"\bfor (\w+) in (\S+)", line)}
    line = re.sub(r"\$\([^)]*\)", "toy-pager", line)
    return re.sub(r"\$(\w+)", lambda m: values.get(m.group(1), f"<{m.group(1)}>"), line)


def commands(text: str) -> list[tuple[int, list[str], bool]]:
    """文字里每一处 fresh-repro <子命令> ... 的 argv（不含 fresh-repro 本身）。"""
    out, defined = [], _assignments(text)
    for number, snippet, full in _snippets(text):
        for segment in re.split(r"&&|\|\||;|\||\(|\)|\bdo\b|\bdone\b", _expand(snippet, defined)):
            try:
                tokens = shlex.split(segment)
            except ValueError:
                continue
            if "fresh-repro" not in tokens:
                continue
            argv = tokens[tokens.index("fresh-repro") + 1 :]
            if argv and re.fullmatch(r"[a-z]+", argv[0]):  # 后面不是子命令的是在说项目名
                out.append((number, argv, full))
    return out


def _subparsers(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    (action,) = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    return dict(action.choices)


def problem(parser: argparse.ArgumentParser, argv: list[str], full: bool) -> str | None:
    """这条命令哪里对不上 CLI；对得上返回 None。"""
    subs = _subparsers(parser)
    if argv[0] not in subs:
        return f"no subcommand {argv[0]!r}"
    if full:
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err):
                args = parser.parse_args(argv)
        except SystemExit:
            return err.getvalue().strip().splitlines()[-1]
        config = getattr(args, "config", None)
        if config is not None and "<" not in str(config) and not (ROOT / config).is_file():
            return f"--config {config} does not exist"
        if argv[0] == "run":
            # 题号：--lures 时是 lures/ 下的变体，--paraphrase 时是 paraphrases/ 下的变体（写题目
            # 或变体 id 都行），否则是 tasks/ 下的题
            where = ROOT / (
                "lures" if args.lures else "paraphrases" if args.paraphrase else "tasks"
            )
            dirs = {i: f"{i.removesuffix('--para')}--para" if args.paraphrase else i
                    for i in args.tasks}  # fmt: skip
            missing = [i for i, d in dirs.items() if "<" not in i and not (where / d).is_dir()]
            if missing:
                return f"no {', '.join(missing)} in {where.name}/"
        return None
    sub = subs[argv[0]]
    known = sub._option_string_actions
    for token in argv[1:]:
        if token.startswith("-") and token not in ("-", "--"):
            if token.split("=", 1)[0] not in known:
                return f"{argv[0]} has no option {token}"
    choices = [a for a in sub._actions if a.choices and not a.option_strings]
    rest = [t for t in argv[1:] if not t.startswith("-")]
    if choices and rest and rest[0] not in choices[0].choices and re.fullmatch(r"[a-z]+", rest[0]):
        return f"{argv[0]} {rest[0]!r} is not one of {sorted(choices[0].choices)}"
    return None


def test_every_documented_command_matches_the_cli():
    parser = build_parser()
    found, problems = 0, []
    for doc in _docs():
        for number, argv, full in commands(doc.read_text()):
            found += 1
            why = problem(parser, argv, full)
            if why:
                problems.append(
                    f"{doc.relative_to(ROOT)}:{number}: fresh-repro {' '.join(argv)}: {why}"
                )
    assert found > 50  # 抽取本身没坏
    assert not problems, "\n".join(problems)


# --- 抽取和核对本身 -------------------------------------------------------------------------


def test_commands_are_taken_from_blocks_and_inline_code():
    text = "\n".join(
        [
            "先跑 `uv run fresh-repro doctor`，再看 fresh-repro 的输出。",
            "```bash",
            "for c in dsh-code opencode; do uv run fresh-repro run --config configs/$c.yaml; done",
            "N=5; uv run fresh-repro run --config configs/oracle.yaml --epochs $N $(ls tasks)",
            'IDS=$(python -c "print(1)")',
            "uv run fresh-repro run --config configs/oracle.yaml --max-samples $P $IDS",
            "git clone https://example.invalid/fresh-repro.git && cd fresh-repro  # 克隆",
            "uv run fresh-repro egress up && uv run fresh-repro egress check",
            "src/freshrepro/cli.py   # fresh-repro run / selfcheck",
            "```",
        ]
    )
    assert commands(text) == [
        (1, ["doctor"], False),
        (3, ["run", "--config", "configs/dsh-code.yaml"], True),
        (4, ["run", "--config", "configs/oracle.yaml", "--epochs", "5", "toy-pager"], True),
        (6, ["run", "--config", "configs/oracle.yaml", "--max-samples", "<P>", "toy-pager"], True),
        (8, ["egress", "up"], True),
        (8, ["egress", "check"], True),
    ]


@pytest.mark.parametrize(
    "argv, full, expected",
    [
        (["doctor"], True, None),
        (["doktor"], False, "no subcommand 'doktor'"),
        (["estimate", "results/x", "--runz", "3"], True, "unrecognized arguments: --runz"),
        (["egress", "sideways"], True, "invalid choice: 'sideways'"),
        (
            ["run", "--config", "configs/nope.yaml"],
            True,
            "--config configs/nope.yaml does not exist",
        ),
        (["run", "--config", "configs/<配置>.yaml", "--lures"], True, None),
        (["run", "--config", "configs/oracle.yaml", "toy-pagr"], True, "no toy-pagr in tasks/"),
        (
            ["run", "--config", "configs/oracle.yaml", "--lures", "toy-pager"],
            True,
            "no toy-pager in lures/",
        ),
        (["run", "--config", "configs/oracle.yaml", "--lures", "toy-pager--exfil"], True, None),
        (["run"], False, None),  # 正文里只提到命令
        (["run", "/", "selfcheck"], False, None),
        (["selfcheck", "--oracel"], False, "selfcheck has no option --oracel"),
        (["egress", "sideways"], False, "egress 'sideways' is not one of"),
    ],
)
def test_problem(argv, full, expected):
    why = problem(build_parser(), argv, full)
    assert why == expected if expected is None else expected in why
