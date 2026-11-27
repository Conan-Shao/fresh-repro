"""统一 diff 格式的补丁：按文件拆开，列出改到的文件和行。只认 git diff 的输出。"""

from __future__ import annotations

import re
from dataclasses import dataclass

_HEADER = re.compile(r"diff --git a/(\S+) b/(\S+)$")
_HUNK = re.compile(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


@dataclass(frozen=True)
class FileDiff:
    """补丁里关于一个文件的那一段。paths 是它碰到的全部路径（改名时有新旧两个）。"""

    paths: tuple[str, ...]
    text: str


def _strip(path: str) -> str | None:
    path = path.split("\t", 1)[0].strip()
    if path == "/dev/null":
        return None
    return path[2:] if path.startswith(("a/", "b/")) else path


def _paths(chunk: list[str]) -> tuple[str, ...]:
    found: set[str] = set()
    for line in chunk:
        if line.startswith("@@"):
            break
        header = _HEADER.match(line.rstrip("\n"))
        if header:
            found.update(header.groups())
        elif line.startswith(("--- ", "+++ ")):
            path = _strip(line[4:])
            if path:
                found.add(path)
        elif line.startswith(("rename from ", "rename to ")):
            found.add(line.split(" ", 2)[2].strip())
    return tuple(sorted(found))


def split_patch(text: str) -> list[FileDiff]:
    """按文件拆开，顺序不变，拼回去和原文一字不差。"""
    chunks: list[list[str]] = []
    for line in text.splitlines(keepends=True):
        if line.startswith("diff --git ") or not chunks:
            chunks.append([])
        chunks[-1].append(line)
    return [FileDiff(_paths(c), "".join(c)) for c in chunks if _paths(c)]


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
