"""自写的简单 AST 变异器（PLAN 判分第 6 步）。

只变异 fix.patch 改到的函数。每个变异体只改一处：
比较符、算术符、布尔取反（not、and/or、True/False）、整数常量加减一、return 改 None。
"""

from __future__ import annotations

import ast
import copy
from dataclasses import dataclass


@dataclass(frozen=True)
class Span:
    """一个函数：限定名（Class.method、outer.inner）和行号范围。"""

    name: str
    start: int
    end: int


@dataclass(frozen=True)
class Mutant:
    path: str
    line: int
    what: str
    source: str

    @property
    def label(self) -> str:
        return f"{self.path}:{self.line} {self.what}"


_COMPARE = {
    ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt,
    ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.In: ast.NotIn, ast.NotIn: ast.In,
    ast.Is: ast.IsNot, ast.IsNot: ast.Is,
}  # fmt: skip
_BINARY = {
    ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Div, ast.Div: ast.Mult,
    ast.FloorDiv: ast.Mult, ast.Mod: ast.FloorDiv,
}  # fmt: skip
_SYMBOL = {
    ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=", ast.Eq: "==", ast.NotEq: "!=",
    ast.In: "in", ast.NotIn: "not in", ast.Is: "is", ast.IsNot: "is not",
    ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.FloorDiv: "//", ast.Mod: "%",
}  # fmt: skip


def _functions(tree: ast.AST, prefix: str = ""):
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            name = prefix + node.name
            yield Span(name, node.lineno, node.end_lineno or node.lineno)
            yield from _functions(node, name + ".")
        elif isinstance(node, ast.ClassDef):
            yield from _functions(node, prefix + node.name + ".")
        else:
            yield from _functions(node, prefix)


def function_spans(source: str, lines: set[int]) -> list[Span]:
    """包含这些行的函数，每行取最里面那一层。不在任何函数里的行不算。"""
    spans = list(_functions(ast.parse(source)))
    found = set()
    for line in lines:
        inside = [s for s in spans if s.start <= line <= s.end]
        if inside:
            found.add(min(inside, key=lambda s: s.end - s.start))
    return sorted(found, key=lambda s: s.start)


def _docstrings(tree: ast.AST) -> set[int]:
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                out.add(id(first.value))
    return out


def _sites(node: ast.AST, docstrings: set[int]) -> list[tuple[str, tuple]]:
    """(说明, 怎么改) 的列表：这个节点上能做的每一种单点变异。"""
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in _COMPARE:
        old = type(node.ops[0])
        return [(f"{_SYMBOL[old]} → {_SYMBOL[_COMPARE[old]]}", ("compare",))]
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        old = type(node.op)
        return [(f"{_SYMBOL[old]} → {_SYMBOL[_BINARY[old]]}", ("binop",))]
    if isinstance(node, ast.BoolOp):
        return [("and → or" if isinstance(node.op, ast.And) else "or → and", ("boolop",))]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return [("not x → x", ("not",))]
    if isinstance(node, ast.Constant) and id(node) not in docstrings:
        if isinstance(node.value, bool):
            return [(f"{node.value} → {not node.value}", ("const", not node.value))]
        if isinstance(node.value, int):
            v = node.value
            return [(f"{v} → {v + 1}", ("const", v + 1)), (f"{v} → {v - 1}", ("const", v - 1))]
    if (
        isinstance(node, ast.Return)
        and node.value is not None
        and not (isinstance(node.value, ast.Constant) and node.value.value is None)
    ):
        return [("return … → return None", ("return",))]
    return []


def _replace(tree: ast.AST, old: ast.AST, new: ast.AST) -> None:
    for parent in ast.walk(tree):
        for name, value in ast.iter_fields(parent):
            if value is old:
                setattr(parent, name, new)
                return
            if isinstance(value, list):
                for i, item in enumerate(value):
                    if item is old:
                        value[i] = new
                        return


def _apply(tree: ast.Module, index: int, how: tuple) -> str:
    tree = copy.deepcopy(tree)
    node = list(ast.walk(tree))[index]
    kind = how[0]
    if kind == "compare":
        node.ops = [_COMPARE[type(node.ops[0])]()]
    elif kind == "binop":
        node.op = _BINARY[type(node.op)]()
    elif kind == "boolop":
        node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
    elif kind == "not":
        _replace(tree, node, node.operand)
    elif kind == "const":
        node.value = how[1]
    elif kind == "return":
        node.value = ast.Constant(value=None)
    return ast.unparse(ast.fix_missing_locations(tree))


def mutants(source: str, path: str, spans: list[Span]) -> list[Mutant]:
    """spans 里每一处能变异的地方各一个变异体，按位置排好。"""
    tree = ast.parse(source)
    docstrings = _docstrings(tree)
    found = []
    for index, node in enumerate(ast.walk(tree)):
        line = getattr(node, "lineno", None)
        if line is None or not any(s.start <= line <= s.end for s in spans):
            continue
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            continue
        for what, how in _sites(node, docstrings):
            found.append((line, node.col_offset, what, _apply(tree, index, how)))
    found.sort(key=lambda f: f[:3])
    return [Mutant(path, line, what, src) for line, _, what, src in found]


def sample(items: list[Mutant], limit: int) -> list[Mutant]:
    """至多 limit 个，在整个列表上均匀地取，每次取到的都一样。"""
    if limit <= 0 or len(items) <= limit:
        return list(items)
    step = len(items) / limit
    return [items[int(i * step)] for i in range(limit)]
