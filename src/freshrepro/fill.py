"""9.16：报告正文里的数字和按区间下的结论，由脚本从 metrics.json 填。

正文里写成 `<!--fill 来源:表达式-->值<!--/fill-->`，`fresh-repro fill` 只换两个注释中间的值，
注释留着，下次结果变了再填一遍。来源是和正文同一目录下的 `<来源>/metrics.json`（`formal:` 就是
`report/formal/metrics.json`）。表达式两种：

- `路径|格式`：路径是 metrics.json 里用点连起来的键，`test.` 开头的可以省掉 `splits.`；
  格式见 FORMATS。
- `函数(路径, 参数…)`：对每个配置一项的表或比较列表做汇总，见 FUNCTIONS。
  不带 `_en` 的写中文，带 `_en` 的写英文。

填不上（路径不存在、格式或函数不认识、来源没有 metrics.json）报错，一次把所有问题都列出来。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

MARK = re.compile(r"<!--fill (?P<expr>[^>]*?)-->(?P<value>[^<\n]*?)<!--/fill-->")
OPEN = re.compile(r"<!--fill ")


class FillError(ValueError):
    pass


def _pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def _pp(x: float) -> str:
    return f"{100 * x:.1f}"


def _interval(v: dict, sep: str) -> str:
    return f"{_pct(v['low'])}{sep}{_pct(v['high'])}"


FORMATS: dict[str, Callable[[object], str]] = {
    "pct": _pct,  # 比例写成百分数，一位小数（和 report.md 一样）
    "pp": _pp,  # 差值写成百分点，一位小数，不带单位
    "num1": lambda x: f"{x:.1f}",
    "num2": lambda x: f"{x:.2f}",
    "int": lambda x: str(int(x)),
    "usd": lambda x: f"${x:.3f}",  # 平均费用（和 report.md 一样三位小数）
    "usd2": lambda x: f"${x:.2f}",  # 总费用
    "ci": lambda v: _interval(v, " 至 "),  # {low, high} 的区间
    "ci_en": lambda v: _interval(v, "–"),
    "text": str,
}

_ZH_NUM = "零一二三四五六七八九十"
_EN_NUM = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]


def _zh(n: int) -> str:
    """量词前的中文数：两对、两个。"""
    if n == 2:
        return "两"
    return _ZH_NUM[n] if n <= 10 else str(n)


def _en(n: int) -> str:
    return _EN_NUM[n] if n <= 10 else str(n)


def _get(root: dict, path: str) -> object:
    node: object = root
    keys = path.split(".")
    if keys and isinstance(root, dict) and keys[0] not in root and "splits" in root:
        node = root["splits"]
    for k in keys:
        if not isinstance(node, dict) or k not in node:
            raise FillError(f"{path}: not in metrics.json")
        node = node[k]
    return node


def _per_config(root: dict, path: str, field: str) -> dict[str, float]:
    table = _get(root, path)
    if not isinstance(table, dict) or not table:
        raise FillError(f"{path}: not a table with one entry per configuration")
    out = {}
    for name, row in table.items():
        v = _get(row, field) if isinstance(row, dict) else None
        if not isinstance(v, (int, float)):
            raise FillError(f"{path}.{name}.{field}: no value")
        out[name] = v
    return out


def _fmt(name: str) -> Callable[[object], str]:
    if name not in FORMATS:
        raise FillError(f"unknown format {name!r} (known: {', '.join(FORMATS)})")
    return FORMATS[name]


def _span(root: dict, path: str, field: str, fmt: str = "pct", sep: str = " 至 ") -> str:
    values = _per_config(root, path, field)
    f = _fmt(fmt)
    lo, hi = f(min(values.values())), f(max(values.values()))
    return lo if lo == hi else f"{lo}{sep}{hi}"


def _extreme(root: dict, path: str, field: str, pick: Callable, sep: str) -> str:
    values = _per_config(root, path, field)
    best = pick(values.values())
    return sep.join(sorted(n for n, v in values.items() if v == best))


def _comparisons(root: dict, path: str) -> tuple[int, list[str], list[str]]:
    rows = _get(root, path)
    if not isinstance(rows, list) or not rows:
        raise FillError(f"{path}: not a list of comparisons")
    zh, en = [], []
    for c in rows:
        if c.get("verdict") in ("better", "worse"):
            up = c["verdict"] == "better"
            zh.append(f"“{c['now']} {'高于' if up else '低于'} {c['base']}”")
            en.append(f"“{c['now']} {'above' if up else 'below'} {c['base']}”")
    return len(rows), zh, en


def _verdicts(root: dict, path: str) -> str:
    n, reliable, _ = _comparisons(root, path)
    rest = n - len(reliable)
    if not reliable:
        return "一对比较没有可靠差异" if n == 1 else f"{_zh(n)}对都没有可靠差异"
    if rest == 0:
        return f"{_zh(n)}对都可靠：{'、'.join(reliable)}"
    tail = f"其余{_zh(rest)}对没有可靠差异"
    if len(reliable) == 1:
        return f"{_zh(n)}对里只有{reliable[0]}可靠，{tail}"
    return f"{_zh(n)}对里有{_zh(len(reliable))}对可靠：{'、'.join(reliable)}，{tail}"


def _verdicts_en(root: dict, path: str) -> str:
    n, _, reliable = _comparisons(root, path)
    rest = n - len(reliable)
    shows = "shows" if rest == 1 else "show"
    if not reliable:
        if n == 1:
            return "the one comparison shows no reliable difference"
        return f"none of the {_en(n)} comparisons shows a reliable difference"
    if rest == 0:
        return f"all {_en(n)} comparisons are reliable ({', '.join(reliable)})"
    tail = f"the other {_en(rest)} {shows} no reliable difference"
    if len(reliable) == 1:
        return f"only {reliable[0]} of {_en(n)} comparisons is reliable; {tail}"
    return (
        f"{_en(len(reliable))} of {_en(n)} comparisons are reliable ({', '.join(reliable)}); {tail}"
    )


def _excluding_zero(root: dict, path: str) -> list[str]:
    low = _per_config(root, path, "low")
    high = _per_config(root, path, "high")
    return sorted(n for n in low if low[n] > 0 or high[n] < 0)


def _zero(root: dict, path: str) -> str:
    names = _excluding_zero(root, path)
    if not names:
        return "区间都碰到或跨过 0"
    return f"{_zh(len(names))}个配置（{'、'.join(names)}）的区间不跨 0，其余的碰到或跨过 0"


def _zero_en(root: dict, path: str) -> str:
    names = _excluding_zero(root, path)
    if not names:
        return "every interval touches or crosses 0"
    n = len(names)
    which = "configuration" if n == 1 else "configurations"
    listed = ", ".join(names)
    return f"for {_en(n)} {which} ({listed}) the interval excludes 0; the others touch or cross 0"


FUNCTIONS: dict[str, Callable[..., str]] = {
    # span(表, 字段[, 格式])：各配置这个字段的最小到最大，一样时只写一个
    "span": lambda r, p, f, fmt="pct": _span(r, p, f, fmt, " 至 "),
    "span_en": lambda r, p, f, fmt="pct": _span(r, p, f, fmt, " to "),
    # most / least(表, 字段)：这个字段最大 / 最小的配置，并列的都写
    "most": lambda r, p, f: _extreme(r, p, f, max, "、"),
    "most_en": lambda r, p, f: _extreme(r, p, f, max, ", "),
    "least": lambda r, p, f: _extreme(r, p, f, min, "、"),
    "least_en": lambda r, p, f: _extreme(r, p, f, min, ", "),
    # verdicts(比较列表)：几对里哪几对可靠（区间不跨 0），按 report.md 的配置间比较
    "verdicts": _verdicts,
    "verdicts_en": _verdicts_en,
    # zero(表)：每个配置一行 {low, high}，哪些区间不跨 0
    "zero": _zero,
    "zero_en": _zero_en,
}

_CALL = re.compile(r"^(?P<name>\w+)\((?P<args>[^()]*)\)$")


def evaluate(expr: str, sources: dict[str, dict]) -> str:
    source, sep, body = expr.strip().partition(":")
    if not sep or not body:
        raise FillError(f"{expr!r}: write it as <source>:<expression>")
    if source not in sources:
        raise FillError(f"{expr!r}: no metrics.json for source {source!r}")
    root = sources[source]
    call = _CALL.match(body.strip())
    if call:
        name = call["name"]
        if name not in FUNCTIONS:
            raise FillError(f"{expr!r}: unknown function {name!r} (known: {', '.join(FUNCTIONS)})")
        args = [a.strip() for a in call["args"].split(",") if a.strip()]
        try:
            return FUNCTIONS[name](root, *args)
        except TypeError as e:
            raise FillError(f"{expr!r}: {e}") from None
    path, _, fmt = body.strip().partition("|")
    f = _fmt(fmt or "text")
    value = _get(root, path)
    try:
        return f(value)
    except (TypeError, KeyError, ValueError):
        raise FillError(f"{expr!r}: {path} has no value the format {fmt!r} can write") from None


def fill_text(text: str, sources: dict[str, dict]) -> str:
    """把每个 fill 注释中间的值换成从 sources 算出的；有填不上的，一次报完。"""
    errors: list[str] = []
    closed = {m.start() for m in MARK.finditer(text)}
    for m in OPEN.finditer(text):
        if m.start() not in closed:
            line = text.count("\n", 0, m.start()) + 1
            errors.append(
                f"line {line}: unclosed or malformed <!--fill ...-->"
                " (needs ...<!--/fill--> on the same line)"
            )

    def one(m: re.Match) -> str:
        try:
            value = evaluate(m["expr"], sources)
        except FillError as e:
            line = text.count("\n", 0, m.start()) + 1
            errors.append(f"line {line}: {e}")
            return m.group(0)
        return f"<!--fill {m['expr']}-->{value}<!--/fill-->"

    out = MARK.sub(one, text)
    if errors:
        raise FillError("\n".join(errors))
    return out


def source_names(text: str) -> list[str]:
    return sorted({m["expr"].partition(":")[0].strip() for m in MARK.finditer(text)})


def load_sources(doc: Path, text: str) -> dict[str, dict]:
    out = {}
    for name in source_names(text):
        path = doc.parent / name / "metrics.json"
        if path.exists():
            out[name] = json.loads(path.read_text(encoding="utf-8"))
    return out


def fill_file(doc: str | Path, *, write: bool) -> bool:
    """填一份正文，返回它是不是过时了（write 时已经改好）。来源在正文旁边的 <来源>/metrics.json。"""
    doc = Path(doc)
    text = doc.read_text(encoding="utf-8")
    new = fill_text(text, load_sources(doc, text))
    if new != text and write:
        doc.write_text(new, encoding="utf-8")
    return new != text


_NUMBER = re.compile(
    r"\$\d[\d,]*(?:\.\d+)?"  # 费用
    r"|\d+(?:\.\d+)?%"  # 百分数
    r"|\d+(?:\.\d+)? ?个?百分点|\d+(?:\.\d+)? (?:percentage )?points?\b"
    r"|(?<![\w.])0\.\d+(?!\w|\.\d)"  # 比例、分数、kappa
)
_FENCE = re.compile(r"^```.*?^```", re.S | re.M)


def handwritten_numbers(text: str, *, sections: tuple[str, ...]) -> list[str]:
    """sections（标题开头）里手写的结果数字。

    不算 fill 注释里的和代码块里的；只找百分数、费用、百分点、0.xx 这几种。
    """
    found: list[str] = []
    for block in re.split(r"(?m)^(?=## )", text):
        if not block.startswith(sections):
            continue
        block = _FENCE.sub("", MARK.sub("", block))
        found += _NUMBER.findall(block)
    return found
