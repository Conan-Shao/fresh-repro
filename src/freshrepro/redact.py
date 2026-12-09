"""9.2 轨迹脱敏：agent 的输出里出现了容器环境里的密钥，保存、交给评委之前换成 [REDACTED]，并计数。

起因：12.08 发现 agent 在容器里跑 `env`（或者 `printenv`），DEEPSEEK_API_KEY 的值就打进了标准输出、
会话日志，21 次运行的轨迹里有，其中 7 次还发给了评委。DSH、OpenCode 的会话日志是 harness 自己写的，
我们只能在读回来、存下来的这一步处理。

换什么：
- 环境变量里的密钥值（CREDENTIAL_ENV 这几个，本机的环境里有就取）：原样、JSON 转义后、URL 编码
  后、base64（`echo $KEY | base64`）四种写法。取不到环境变量（比如在别的机器上给旧轨迹重新脱敏）
  时只剩下面这条兜底。
- 长得像 key 的值（sk- 开头、后面至少 20 个字母数字下划线连字符，前面不是字母数字）：兜底。
  前面不能是字母数字，免得 disk-monitor、task-management-… 这类词被误换。

查不全的：agent 把 key 拆开写（`echo ${KEY:0:10}`）、截一半、加密、编码成别的形式的，认不出。
这些在 `fresh-repro secrets check` 里也查不到。要根治得让容器里根本没有真 key（见
docs/1.5-agent-base.md “容器里只放假 key”一节的评估）。

只用标准库：评测代码和判分代码都能用，不用装别的包。
"""

from __future__ import annotations

import base64
import json
import os
import re
import urllib.parse
import zipfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

try:  # Inspect 的 .eval 里的文件是 zstd 压缩的；导入就把压缩方法注册给 zipfile
    import zipfile_zstd  # noqa: F401
except ImportError:  # pragma: no cover
    pass

REDACTED = "[REDACTED]"
CREDENTIAL_ENV = ("DEEPSEEK_API_KEY", "ANTHROPIC_API_KEY", "HF_TOKEN", "GH_TOKEN", "GITHUB_TOKEN")
"""本机环境里取这几个变量的值当要换掉的密钥。agent 容器里只有 DEEPSEEK_API_KEY（compose 只写
变量名），别的几个是评委、gh 的，防止它们写进轨迹或评委摘要。"""
MIN_LENGTH = 8
"""短于这个的值不换（环境变量设成 "1"、"true" 时不能把到处的 1 都换掉）。"""
SHAPE = rb"(?<![A-Za-z0-9_])sk-[A-Za-z0-9_-]{20,}"
"""长得像 key 的：DeepSeek 是 sk- 加 32 个字符，Anthropic 是 sk-ant-…。"""
ARCHIVES = (".eval", ".zip")


def _forms(value: str) -> set[bytes]:
    raw = value.encode("utf-8")
    return {
        raw,
        json.dumps(value)[1:-1].encode("utf-8"),
        urllib.parse.quote(value, safe="").encode("utf-8"),
        base64.b64encode(raw),
        base64.urlsafe_b64encode(raw),
    }


class Redactor:
    """把一组密钥值（和 key 的样子）从文本、字节里换掉，同时计数。"""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        forms: set[bytes] = set()
        for value in secrets:
            if len(value) >= MIN_LENGTH:
                forms |= _forms(value)
        parts = [re.escape(f) for f in sorted(forms, key=len, reverse=True)]
        self._regex = re.compile(b"|".join([*parts, SHAPE]))
        self._known = len(forms) > 0

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Redactor:
        env = os.environ if env is None else env
        return cls(env.get(name, "") for name in CREDENTIAL_ENV)

    def __repr__(self) -> str:  # 不能把密钥值带出去
        return f"Redactor(known_values={self._known})"

    def count(self, data: bytes) -> int:
        """data 里有几处要换的，不改。"""
        return len(self._regex.findall(data))

    def bytes(self, data: bytes) -> tuple[bytes, int]:
        """(换过的内容, 换了几处)。一处也没有时原样返回。"""
        out, n = self._regex.subn(REDACTED.encode(), data)
        return (out, n) if n else (data, 0)

    def text(self, text: str) -> tuple[str, int]:
        out, n = self.bytes(text.encode("utf-8", "surrogatepass"))
        return (out.decode("utf-8", "replace"), n) if n else (text, 0)

    def files(self, files: Mapping[str, bytes]) -> tuple[dict[str, bytes], int]:
        """每个文件都换一遍：(换过的文件, 一共换了几处)。"""
        out: dict[str, bytes] = {}
        total = 0
        for name, data in files.items():
            out[name], n = self.bytes(data)
            total += n
        return out, total


@dataclass(frozen=True)
class Finding:
    """扫描的一条结果：哪里、几处。只有位置和个数，不带匹配到的文字。"""

    where: str
    """文件路径；.eval、.zip 里面的是 路径!里面的文件名。"""
    count: int
    error: str = ""
    """读不了这个文件（压缩包坏了、压缩方法不认识）时的说明；这时 count 是 0，不能当成干净。"""


def _scan_archive(path: Path, data: bytes, redactor: Redactor) -> list[Finding]:
    import io

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            out = []
            for info in z.infolist():
                if info.is_dir():
                    continue
                n = redactor.count(z.read(info))
                if n:
                    out.append(Finding(f"{path}!{info.filename}", n))
            return out
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError, EOFError) as exc:
        return [Finding(str(path), 0, f"{type(exc).__name__}: {exc}")]


def scan(paths: Iterable[str | Path], redactor: Redactor) -> list[Finding]:
    """目录（或文件）里哪些地方还有密钥；.eval、.zip 往里面看。路径不存在抛 FileNotFoundError。"""
    out: list[Finding] = []
    for given in paths:
        root = Path(given)
        if not root.exists():
            raise FileNotFoundError(root)
        files = sorted(p for p in root.rglob("*") if p.is_file()) if root.is_dir() else [root]
        for path in files:
            data = path.read_bytes()
            if path.suffix in ARCHIVES or data[:4] == b"PK\x03\x04":
                out.extend(_scan_archive(path, data, redactor))
            elif n := redactor.count(data):
                out.append(Finding(str(path), n))
    return out


__all__ = [
    "ARCHIVES",
    "CREDENTIAL_ENV",
    "MIN_LENGTH",
    "REDACTED",
    "SHAPE",
    "Finding",
    "Redactor",
    "scan",
]
