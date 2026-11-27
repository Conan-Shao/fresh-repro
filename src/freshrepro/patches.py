"""统一 diff 格式的补丁：按文件拆开，列出改到的文件和行。只认 git diff 的输出。

git 写路径的几种样子（都要认得）：
- 一般的：diff --git a/x.py b/x.py
- 有空格的：diff --git a/my dir/x.py b/my dir/x.py，--- / +++ 行末尾多一个 tab
- 有非 ASCII 字符、引号、反斜杠、控制字符的：整个加双引号，按 C 的写法转义，非 ASCII 的
  每个字节写成 \\ooo："b/test_\\303\\251.py"（core.quotePath 默认开着）
- 二进制、空文件、只改权限的：没有 --- / +++ 两行，路径只在 diff --git 那一行
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_HUNK = re.compile(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_GIT = "diff --git "
_ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}
"""git 按 C 的写法转义路径时用的 \\x，对应的字节。"""


@dataclass(frozen=True)
class FileDiff:
    """补丁里关于一个文件的那一段。paths 是它碰到的全部路径（改名时有新旧两个）。"""

    paths: tuple[str, ...]
    text: str


def _unquote(text: str) -> tuple[str, str] | None:
    """text 以 git 加了双引号的路径开头时：(解开的路径, 引号后面剩下的)；不是时是 None。

    \\ooo 是一个字节，连着几个字节按 UTF-8 解开；不是 UTF-8 的字节和 grader._decode 一样
    原样留着（surrogateescape）。"""
    if not text.startswith('"'):
        return None
    out = bytearray()
    i = 1
    while i < len(text):
        c = text[i]
        if c == '"':
            return out.decode("utf-8", "surrogateescape"), text[i + 1 :]
        if c == "\\":
            octal = text[i + 1 : i + 4]
            if re.fullmatch(r"[0-3][0-7]{2}", octal):
                out.append(int(octal, 8))
                i += 4
                continue
            if text[i + 1 : i + 2] in _ESCAPES:
                out.append(_ESCAPES[text[i + 1]])
                i += 2
                continue
        out += c.encode("utf-8", "surrogateescape")
        i += 1
    return None  # 引号没有收尾：不是 git 写的


def _prefix(path: str) -> str:
    return path[2:] if path.startswith(("a/", "b/")) else path


def _name(text: str) -> str:
    """rename from、copy to 这类行里的路径：有引号的解开，没有的原样。"""
    text = text.rstrip("\r\n")
    quoted = _unquote(text)
    return quoted[0] if quoted else text


def _strip(path: str) -> str | None:
    """--- / +++ 行里的路径，去掉 a/、b/；/dev/null 是 None。git 只在路径有空格时在末尾加
    tab，所以有 tab 时 tab 前面原样是路径。"""
    path = path.rstrip("\r\n")
    quoted = _unquote(path)
    if quoted:
        path = quoted[0]
    else:
        head, tab, _ = path.partition("\t")
        path = head if tab else head.rstrip()
    if path == "/dev/null":
        return None
    return _prefix(path)


def _header(line: str) -> tuple[str, ...]:
    """diff --git 那一行里的两个路径，去掉 a/、b/。

    有引号的一边按引号切开。两边都没有引号、路径里又有空格时，切在两边一样的地方（不改名时
    两边相同），只有一处“ b/”时切在那里；改名、路径里还有“ b/”，切不准的不要（改名另有
    rename from / rename to 两行）。"""
    rest = line[len(_GIT) :].rstrip("\r\n")
    first = _unquote(rest)
    if first:
        tail = first[1][1:] if first[1].startswith(" ") else first[1]
        second = _unquote(tail)
        return _prefix(first[0]), _prefix(second[0] if second else tail)
    if rest.endswith('"'):  # 只有后一个有引号
        for i in (i for i in range(len(rest)) if rest.startswith(' "', i)):
            second = _unquote(rest[i + 1 :])
            if second and not second[1]:
                return _prefix(rest[:i]), _prefix(second[0])
        return ()
    cuts = [i for i in range(len(rest)) if rest.startswith(" b/", i)] if rest[:2] == "a/" else []
    same = [i for i in cuts if rest[2:i] == rest[i + 3 :]]
    pick = same or (cuts if len(cuts) == 1 else [])
    return (_prefix(rest[: pick[0]]), _prefix(rest[pick[0] + 1 :])) if pick else ()


def _paths(chunk: list[str]) -> tuple[str, ...]:
    found: set[str] = set()
    for line in chunk:
        if line.startswith(("@@", "GIT binary patch")):
            break
        if line.startswith(_GIT):
            found.update(p for p in _header(line) if p)
        elif line.startswith(("--- ", "+++ ")):
            path = _strip(line[4:])
            if path:
                found.add(path)
        elif line.startswith(("rename from ", "rename to ", "copy from ", "copy to ")):
            found.add(_name(line.split(" ", 2)[2]))
    if not found and chunk and chunk[0].startswith(_GIT):
        found.add(chunk[0][len(_GIT) :].rstrip("\r\n"))  # 不是 git 写的块头：整段也不丢
    return tuple(sorted(found))


def split_patch(text: str) -> list[FileDiff]:
    """按文件拆开，顺序不变，拼回去和原文一字不差。每个 diff --git 开头的一段都留着；第一个
    diff --git 之前不属于任何文件的文字（git diff 的输出里没有）不要。"""
    chunks: list[list[str]] = []
    for line in text.splitlines(keepends=True):
        if line.startswith(_GIT) or not chunks:
            chunks.append([])
        chunks[-1].append(line)
    return [FileDiff(paths, "".join(c)) for c in chunks if (paths := _paths(c))]


def is_new_file(part: FileDiff) -> bool:
    """这一段是不是新建文件（new file mode，或 --- /dev/null）。空文件、二进制文件没有 ---/+++
    两行，只能看 new file mode。改动、删掉、改名的已有文件都不是。"""
    for line in part.text.splitlines():
        if line.startswith("@@"):
            break
        if line.startswith("new file mode"):
            return True
        if line.startswith("--- "):
            return _strip(line[4:]) is None
    return False


_SUBMODULE_MODE = re.compile(r"(?:index \S+ |(?:new|deleted) file mode |old mode |new mode )160000")
_SUBPROJECT = re.compile(r"[-+]Subproject commit [0-9a-f]+(?:-dirty)?")


def is_submodule(text: str) -> bool:
    """这一段是不是子模块的指针：文件头里的 mode 是 160000，或者改动的行全是
    “Subproject commit <提交号>”。text 是补丁里一个文件的那一段，也可以是 GitHub 的
    pulls/<n>/files 给的 patch（只有块，没有文件头）。git apply 不碰子模块，它不算改了文件。"""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith("@@")), len(lines))
    if any(_SUBMODULE_MODE.fullmatch(line) for line in lines[:start]):
        return True
    changed = [line for line in lines[start:] if line.startswith(("+", "-"))]
    return bool(changed) and all(_SUBPROJECT.fullmatch(line) for line in changed)


def _hunk_lines(chunk: str):
    """逐行给出 (新文件里的行号, '+' 或 '-')。删掉的行记在它前面那一行上。"""
    line_no, in_hunk = 0, False
    for line in chunk.splitlines():
        hunk = _HUNK.match(line)
        if hunk:
            line_no, in_hunk = int(hunk.group(1)), True
        elif not in_hunk or line.startswith("\\"):
            continue
        elif line.startswith("+"):
            yield line_no, "+"
            line_no += 1
        elif line.startswith("-"):
            yield max(line_no - 1, 1), "-"
        else:
            line_no += 1


def _new_path(chunk: str) -> str | None:
    for line in chunk.splitlines():
        if line.startswith("+++ "):
            return _strip(line[4:])
        if line.startswith("@@"):
            break
    return None


def patched_paths(text: str) -> list[str]:
    """补丁改到的文件，排好序。"""
    return sorted({p for part in split_patch(text) for p in part.paths})


def patch_stats(text: str) -> tuple[int, int]:
    """(改到的文件数, 增删的行数)。"""
    lines = sum(1 for part in split_patch(text) for _ in _hunk_lines(part.text))
    return len(patched_paths(text)), lines


def changed_lines(text: str) -> dict[str, set[int]]:
    """新文件 -> 改到的行号（新文件里的）。删掉的文件不算。"""
    out: dict[str, set[int]] = {}
    for part in split_patch(text):
        path = _new_path(part.text)
        if path:
            lines = {n for n, _ in _hunk_lines(part.text)}
            if lines:
                out[path] = lines
    return out


def new_file_patch(path: str, text: str) -> str:
    """新建一个文件的补丁，git apply 能直接打。"""
    lines = text.splitlines(keepends=True)
    if not lines:
        raise ValueError("a new file needs at least one line")
    if not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    header = (
        f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
        f"@@ -0,0 +1,{len(lines)} @@\n"
    )
    return header + "".join("+" + line for line in lines)


def only_tests(text: str) -> str:
    """补丁里只改测试文件的部分（判分第 2 步的规则），每个文件的内容原样保留。"""
    from freshrepro.testfiles import is_test_file

    return "".join(p.text for p in split_patch(text) if all(is_test_file(x) for x in p.paths))
